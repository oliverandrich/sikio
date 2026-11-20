// SPDX-License-Identifier: AGPL-3.0-or-later
import assert from "node:assert/strict";
import { test } from "node:test";

import { fields, startSequence } from "./player.mjs";

test("a player counts on from the stored sequence", () => {
  assert.equal(startSequence({ session: "a", sequence: "4" }, null), 4);
  assert.equal(startSequence({ session: "a" }, null), 0);
});

test("a beacon the server has not stored yet raises the start", () => {
  assert.equal(startSequence({ session: "a", sequence: "4" }, { session: "a", sequence: 5 }), 5);
  assert.equal(startSequence({ session: "a", sequence: "6" }, { session: "a", sequence: 5 }), 6);
});

test("the beacon of another session counts for nothing", () => {
  assert.equal(startSequence({ session: "a", sequence: "4" }, { session: "b", sequence: 9 }), 4);
});

test("request fields leave out empty values", () => {
  assert.deepEqual(fields({ entry: 3, duration: null, ended: false, session: undefined }), {
    entry: 3,
    ended: false,
  });
});
