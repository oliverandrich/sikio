// SPDX-License-Identifier: AGPL-3.0-or-later
import assert from "node:assert/strict";
import { test } from "node:test";

import { dropIndex, keyIndex, mountQueue, place, shifts } from "./queue_sort.mjs";

test("the drop index counts the middles above the pointer", () => {
  assert.equal(dropIndex([10, 30, 50], 5), 0);
  assert.equal(dropIndex([10, 30, 50], 40), 2);
  assert.equal(dropIndex([10, 30, 50], 99), 3);
});

test("rows between the old and new place shift by one", () => {
  assert.deepEqual(shifts(0, 2, 3), [-1, -1, 0]);
  assert.deepEqual(shifts(2, 0, 3), [1, 1, 0]);
  assert.deepEqual(shifts(1, 1, 3), [0, 0, 0]);
});

test("the arrow keys move one place within the queue", () => {
  assert.equal(keyIndex("ArrowUp", 2, 3), 1);
  assert.equal(keyIndex("ArrowDown", 0, 3), 1);
  assert.equal(keyIndex("ArrowUp", 0, 3), null);
  assert.equal(keyIndex("ArrowDown", 2, 3), null);
  assert.equal(keyIndex("Enter", 1, 3), null);
});

// Rows as named nodes; before() and after() record where the moved row went.
const row = (name, log) => ({
  name,
  before: (moved) => log.push(`${moved.name} before ${name}`),
  after: (moved) => log.push(`${moved.name} after ${name}`),
});

test("a row goes before the row now at its index, or after the last", () => {
  const log = [];
  const [a, b, c] = ["a", "b", "c"].map((name) => row(name, log));
  place(a, [b, c], 1);
  place(a, [b, c], 2);
  place(c, [a, b], 0);
  assert.deepEqual(log, ["a before c", "a after c", "c before a"]);
});

test("a failed move reloads the page", () => {
  const listeners = {};
  const list = { addEventListener: (name, listener) => (listeners[name] ??= []).push(listener) };
  let reloads = 0;
  mountQueue(list, { reload: () => reloads++ });
  const fromHandle = { target: { closest: () => ({}) } };
  const elsewhere = { target: { closest: () => null } };
  for (const name of ["htmx:response:error", "htmx:error"]) {
    for (const listener of listeners[name]) {
      listener(fromHandle);
      listener(elsewhere);
    }
  }
  assert.equal(reloads, 2);
});
