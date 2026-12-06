// SPDX-License-Identifier: AGPL-3.0-or-later
import assert from "node:assert/strict";
import { test } from "node:test";

import { placeTopTitle } from "./top_title.mjs";

// Stand-ins for the elements placeTopTitle reads: a box with its bottom edge and its text.
const box = (bottom, extra = {}) => ({
  offsetParent: {},
  textContent: " Title ",
  dataset: {},
  getBoundingClientRect: () => ({ bottom }),
  ...extra,
});

class Row {
  constructor(height) {
    this.offsetHeight = height;
    this.dataset = {};
    this.children = [];
    this.attributes = new Set();
  }
  toggleAttribute(name, on) {
    if (on) this.attributes.add(name);
    else this.attributes.delete(name);
  }
  replaceChildren(...nodes) {
    this.children = nodes.filter((n) => n !== "");
    this.replaced = (this.replaced ?? 0) + 1;
  }
}

const page = ({ headings, scroll = 100 }) => {
  const row = new Row(72);
  globalThis.scrollY = scroll;
  globalThis.document = {
    getElementById: (id) => (id === "top-title" ? row : null),
    querySelectorAll: () => headings,
    createElement: (tag) => ({ tag }),
  };
  return row;
};

test("the row shows a heading once its bottom passed under it", () => {
  const heading = box(100);
  const row = page({ headings: [heading] });
  placeTopTitle();
  assert.ok(row.attributes.has("data-shown"));
  assert.deepEqual(row.children, []);
  heading.getBoundingClientRect = () => ({ bottom: 72 });
  placeTopTitle();
  assert.deepEqual(row.children, ["Title"]);
});

test("a hidden heading gives way to the next", () => {
  const row = page({ headings: [box(10, { offsetParent: null, textContent: "Hidden" }), box(10)] });
  placeTopTitle();
  assert.deepEqual(row.children, ["Title"]);
});

test("data-top-title names the text, and data-top-icon adds its image", () => {
  const head = box(50, { dataset: { topTitle: "Episode", topIcon: "/pictures/a" } });
  const row = page({ headings: [head] });
  placeTopTitle();
  assert.equal(row.children.length, 2);
  assert.deepEqual(row.children[0], { tag: "img", src: "/pictures/a", alt: "" });
  assert.equal(row.children[1], "Episode");
});

test("an unchanged text leaves the row's nodes alone", () => {
  const row = page({ headings: [box(10)] });
  placeTopTitle();
  placeTopTitle();
  assert.equal(row.replaced, 1);
});

test("at the top the row has no backing", () => {
  const row = page({ headings: [box(300)], scroll: 0 });
  placeTopTitle();
  assert.equal(row.attributes.has("data-shown"), false);
});
