// SPDX-License-Identifier: AGPL-3.0-or-later
import assert from "node:assert/strict";
import { test } from "node:test";

import { markSelected, openList, togglePanel } from "./list.mjs";

const view = (overflowY = "auto") => {
  const scrolled = [];
  return {
    innerHeight: 800,
    scrolled,
    getComputedStyle: () => ({ overflowY }),
    scrollBy: (x, y) => scrolled.push(y),
  };
};

// A list with an optional selected row at `top`..`bottom` and an optional held sentinel.
const list = ({ selected = null, sentinel = null, pane = null } = {}) => {
  const listeners = {};
  return {
    querySelector: (selector) => (selector.startsWith("#rows-earlier") ? sentinel : selected),
    closest: () => pane,
    addEventListener: (name, listener) => (listeners[name] = listener),
    emit: (name, event = {}) => listeners[name](event),
  };
};

const row = (top, bottom = top + 100) => {
  const calls = [];
  return {
    calls,
    top,
    getBoundingClientRect() {
      return { top: this.top, bottom };
    },
    scrollIntoView: (options) => calls.push(options),
  };
};

test("centres a selected row outside the viewport", () => {
  for (const selected of [row(1200), row(-200)]) {
    openList(list({ selected }), view());
    assert.deepEqual(selected.calls, [{ block: "center" }]);
  }
});

test("leaves a visible selected row in place", () => {
  const selected = row(300);
  openList(list({ selected }), view());
  assert.deepEqual(selected.calls, []);
});

test("shows the held sentinel above the rows", () => {
  const sentinel = { hidden: true, removeAttribute: () => (sentinel.hidden = false) };
  openList(list({ sentinel }), view());
  assert.equal(sentinel.hidden, false);
});

// Rows load above `first`, which moves from `from` to `to`; returns what scrolled by how much.
const shift = (overflowY, from, to, id = "rows-earlier") => {
  const first = row(from);
  const scrolled = [];
  const pane = { scrollBy: (x, y) => scrolled.push(y) };
  const page = view(overflowY);
  const shown = list({ pane });
  openList(shown, page);
  shown.emit("htmx:before:swap", { target: { id, nextElementSibling: first } });
  first.top = to;
  shown.emit("htmx:after:swap");
  return { pane: scrolled, page: page.scrolled };
};

test("keeps the first row in place when rows load above it", () => {
  assert.deepEqual(shift("auto", 100, 2800), { pane: [2700], page: [] });
});

test("scrolls the page where the pane does not scroll", () => {
  assert.deepEqual(shift("visible", 0, 500), { pane: [], page: [500] });
});

test("leaves other swaps alone", () => {
  assert.deepEqual(shift("auto", 0, 500, "rows-later"), { pane: [], page: [] });
});

const link = (id, current = false) => {
  const attributes = new Map(current ? [["aria-current", "true"]] : []);
  return {
    id: `play-${id}`,
    getAttribute: (name) => attributes.get(name) ?? null,
    setAttribute: (name, value) => attributes.set(name, value),
    removeAttribute: (name) => attributes.delete(name),
  };
};

test("moves the selection to the row of the shown item", () => {
  const old = link(1, true);
  const next = link(2);
  const rows = {
    querySelectorAll: () => [old],
    querySelector: (selector) => (selector === "#play-2" ? next : null),
  };
  markSelected({ dataset: { entryId: "2" } }, rows);
  assert.equal(old.getAttribute("aria-current"), null);
  assert.equal(next.getAttribute("aria-current"), "true");
});

test("clears the selection when the item is not listed", () => {
  const old = link(1, true);
  const rows = { querySelectorAll: () => [old], querySelector: () => null };
  markSelected({ dataset: { entryId: "9" } }, rows);
  assert.equal(old.getAttribute("aria-current"), null);
});

// A search button, its form and field; `events` records what the field dispatched.
const search = ({ open = false, value = "" } = {}) => {
  const events = [];
  const attributes = new Map([["aria-expanded", String(open)]]);
  const input = { value, focused: false, focus: () => (input.focused = true), dispatchEvent: (e) => events.push(e.type) };
  const form = { hidden: !open, querySelector: () => input };
  const button = {
    getAttribute: (name) => attributes.get(name),
    setAttribute: (name, v) => attributes.set(name, v),
  };
  return { button, form, input, events };
};

test("opening the search shows the field and focuses it", () => {
  const { button, form, input, events } = search();
  togglePanel(button, form);
  assert.equal(form.hidden, false);
  assert.equal(button.getAttribute("aria-expanded"), "true");
  assert.equal(input.focused, true);
  assert.deepEqual(events, []);
});

test("closing the search empties it and searches again", () => {
  const { button, form, input, events } = search({ open: true, value: "bridges" });
  togglePanel(button, form);
  assert.equal(form.hidden, true);
  assert.equal(button.getAttribute("aria-expanded"), "false");
  assert.equal(input.value, "");
  assert.deepEqual(events, ["search"]);
});

test("a panel without a search field only shows and hides", () => {
  const { button } = search();
  const panel = { hidden: true, querySelector: () => null };
  togglePanel(button, panel);
  assert.equal(panel.hidden, false);
  togglePanel(button, panel);
  assert.equal(panel.hidden, true);
  assert.equal(button.getAttribute("aria-expanded"), "false");
});

test("closing an empty search sends nothing", () => {
  const { button, form, events } = search({ open: true });
  togglePanel(button, form);
  assert.deepEqual(events, []);
});
