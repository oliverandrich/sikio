// SPDX-License-Identifier: AGPL-3.0-or-later
import assert from "node:assert/strict";
import { test } from "node:test";

import { fields, follow, resume } from "./player.mjs";

const rendered = { session: "a", sequence: "4", position: "10" };

test("a player resumes where the dock rendered it", () => {
  assert.deepEqual(resume(rendered, null), { sequence: 4, position: 10 });
  assert.deepEqual(resume({ session: "a" }, null), { sequence: 0, position: 0 });
});

test("a beacon the server had not stored yet wins with its sequence and position", () => {
  const beacon = { session: "a", sequence: 5, position: 42 };
  assert.deepEqual(resume(rendered, beacon), { sequence: 5, position: 42 });
});

test("a beacon the server stored already counts for nothing", () => {
  const beacon = { session: "a", sequence: 4, position: 42 };
  assert.deepEqual(resume(rendered, beacon), { sequence: 4, position: 10 });
});

test("the beacon of another session counts for nothing", () => {
  const beacon = { session: "b", sequence: 9, position: 42 };
  assert.deepEqual(resume(rendered, beacon), { sequence: 4, position: 10 });
});

test("request fields leave out empty values", () => {
  assert.deepEqual(fields({ entry: 3, duration: null, ended: false, session: undefined }), {
    entry: 3,
    ended: false,
  });
});

// The dock of entry 7 in session "mine", rendered at stamp 100.
const dock = { entry: "7", session: "mine", updated: "100" };
const state = (fields) => ({ entry: 7, session: "theirs", status: "in_progress", updated: 200, ...fields });

test("another session on the dock's entry interrupts it", () => {
  assert.equal(follow(dock, state({})), "interrupt");
});

test("a mark by hand that ends the session moves on or closes", () => {
  assert.equal(follow(dock, state({ session: null, status: "heard" })), "next");
  assert.equal(follow(dock, state({ session: null, status: "archived" })), "next");
  assert.equal(follow(dock, state({ session: null, status: "new" })), "close");
});

test("the dock's own session, another entry and an older state change nothing", () => {
  assert.equal(follow(dock, state({ session: "mine" })), null);
  assert.equal(follow(dock, state({ entry: 8 })), null);
  assert.equal(follow(dock, state({ updated: 99 })), null);
  assert.equal(follow(dock, state({ session: null, status: "in_progress" })), null);
});
