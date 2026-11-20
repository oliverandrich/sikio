// SPDX-License-Identifier: AGPL-3.0-or-later
import assert from "node:assert/strict";
import { test } from "node:test";

import { fields, resume } from "./player.mjs";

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
