// SPDX-License-Identifier: AGPL-3.0-or-later
import assert from "node:assert/strict";
import { test } from "node:test";

import { clock, left, nextSpeed, skipped, speedLabel, where } from "./audio_face.mjs";

test("a clock shows minutes, and hours from one hour", () => {
  assert.equal(clock(65.9), "1:05");
  assert.equal(clock(3700), "1:01:40");
  assert.equal(clock(-3), "0:00");
  assert.equal(clock(Number.NaN), "0:00");
});

test("the time left carries a minus sign and needs a duration", () => {
  assert.equal(left(65, 3700), "−1:00:35");
  assert.equal(left(4000, 3700), "−0:00");
  assert.equal(left(65, Number.NaN), "");
  assert.equal(left(65, Infinity), "");
});

test("a skip stays within the media", () => {
  assert.equal(skipped(10, -15, 100), 0);
  assert.equal(skipped(90, 30, 100), 100);
  assert.equal(skipped(90, 30, Number.NaN), 120);
});

test("the speed steps up and wraps to the slowest", () => {
  assert.equal(nextSpeed(1), 1.25);
  assert.equal(nextSpeed(1.9), 2);
  assert.equal(nextSpeed(2), 0.75);
  assert.equal(nextSpeed(0.5), 0.75);
});

test("the speed label follows the page's language", () => {
  assert.equal(speedLabel(1.25, "de"), "1,25×");
  assert.equal(speedLabel(1, "en"), "1×");
});

test("the position text names both times", () => {
  assert.equal(where("{position} of {duration}", 65, 3700), "1:05 of 1:01:40");
});
