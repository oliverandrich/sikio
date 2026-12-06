// SPDX-License-Identifier: AGPL-3.0-or-later
import assert from "node:assert/strict";
import { test } from "node:test";

import { mountMenu, unmountMenu } from "./menu.mjs";

// A <details> stand-in: `open` follows the attribute, `inside` are its descendants.
class FakeMenu extends EventTarget {
  constructor(inside) {
    super();
    this.open = true;
    this.inside = new Set(inside);
    this.summary = { focused: false, focus() { this.focused = true; } };
  }
  contains(node) {
    return node === this || this.inside.has(node);
  }
  removeAttribute(name) {
    if (name === "open") this.open = false;
  }
  querySelector(selector) {
    return selector === "summary" ? this.summary : null;
  }
}

const CHOICE = "a:not([data-menu-stay]), button:not([data-menu-stay])";
const node = (choice = false) => ({ closest: (selector) => (choice && selector === CHOICE ? {} : null) });

const click = (target, on) => {
  const event = new Event("click", { bubbles: true });
  Object.defineProperty(event, "target", { value: target });
  on.dispatchEvent(event);
};

const setup = () => {
  const link = node(true);
  const heading = node();
  const menu = new FakeMenu([link, heading]);
  const doc = new EventTarget();
  mountMenu(menu, doc);
  return { menu, doc, link, heading };
};

test("a click outside closes the menu, a click on its heading does not", () => {
  const { menu, doc, heading } = setup();
  click(heading, doc);
  assert.equal(menu.open, true);
  click(node(), doc);
  assert.equal(menu.open, false);
});

test("a choice inside closes the menu", () => {
  const { menu, link } = setup();
  click(link, menu);
  assert.equal(menu.open, false);
});

test("a choice marked data-menu-stay keeps the menu open", () => {
  const { menu } = setup();
  const share = { closest: (selector) => (selector === CHOICE ? null : {}) };
  click(share, menu);
  assert.equal(menu.open, true);
});

test("Escape closes the menu and gives the focus back to its summary", () => {
  const { menu, doc } = setup();
  const other = new Event("keydown");
  other.key = "Enter";
  doc.dispatchEvent(other);
  assert.equal(menu.open, true);
  const escape = new Event("keydown");
  escape.key = "Escape";
  doc.dispatchEvent(escape);
  assert.equal(menu.open, false);
  assert.equal(menu.summary.focused, true);
});

test("an unmounted menu listens no longer", () => {
  const { menu, doc } = setup();
  unmountMenu(menu);
  click(node(), doc);
  assert.equal(menu.open, true);
});
