// SPDX-License-Identifier: AGPL-3.0-or-later
import assert from "node:assert/strict";
import { test } from "node:test";

import { markButton, neighbour, readerKey } from "./reader_keys.mjs";

const key = (name, { target = {}, repeat = false, ...modifiers } = {}) => ({
  key: name,
  repeat,
  target: { tagName: "DIV", closest: () => null, ...target },
  ...modifiers,
});

test("the library keys", () => {
  for (const name of ["j", "k", "m", "s", "f", "?"]) assert.equal(readerKey(key(name)), name);
  assert.equal(readerKey(key("x")), null);
});

test("keys with a modifier, in a field or in a dialog are not the library's", () => {
  assert.equal(readerKey(key("j", { metaKey: true })), null);
  assert.equal(readerKey(key("j", { ctrlKey: true })), null);
  assert.equal(readerKey(key("j", { altKey: true })), null);
  for (const tagName of ["INPUT", "TEXTAREA", "SELECT"]) {
    assert.equal(readerKey(key("j", { target: { tagName } })), null);
  }
  assert.equal(readerKey(key("j", { target: { isContentEditable: true } })), null);
  assert.equal(readerKey(key("j", { target: { closest: () => ({}) } })), null);
});

test("held keys repeat moves but not toggles", () => {
  assert.equal(readerKey(key("j", { repeat: true })), "j");
  for (const name of ["m", "s", "f", "?"]) assert.equal(readerKey(key(name, { repeat: true })), null);
});

test("j and k move to the next and previous row", () => {
  const links = ["a", "b", "c"];
  assert.equal(neighbour(links, "b", "j"), "c");
  assert.equal(neighbour(links, "b", "k"), "a");
  assert.equal(neighbour(links, "c", "j"), null);
  assert.equal(neighbour(links, "a", "k"), null);
  assert.equal(neighbour(links, null, "j"), "a");
  assert.equal(neighbour(links, null, "k"), null);
});

test("m takes a finished item back, and finishes the others", () => {
  const detail = (...ids) => ({
    querySelector: (selector) => (ids.includes(selector) ? selector : null),
  });
  assert.equal(markButton(detail("#mark-new", "#mark-completed")), "#mark-new");
  assert.equal(markButton(detail("#mark-completed")), "#mark-completed");
  assert.equal(markButton(detail()), null);
});
