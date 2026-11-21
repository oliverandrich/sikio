// SPDX-License-Identifier: AGPL-3.0-or-later
import assert from "node:assert/strict";
import { test } from "node:test";

import { listen } from "./live.mjs";

test("each named event reaches its handler with its parsed JSON", () => {
  const stream = new EventTarget();
  const received = [];
  listen(stream, { playback: (value) => received.push(value) });
  const event = new Event("playback");
  event.detail = { data: '{"entry":7}' };
  stream.dispatchEvent(event);
  stream.dispatchEvent(new Event("other"));
  assert.deepEqual(received, [{ entry: 7 }]);
});
