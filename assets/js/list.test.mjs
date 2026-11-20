// SPDX-License-Identifier: AGPL-3.0-or-later
import assert from "node:assert/strict";
import { test } from "node:test";

import { revealSelected } from "./list.mjs";

const row = (top, bottom) => {
  const calls = [];
  return {
    calls,
    getBoundingClientRect: () => ({ top, bottom }),
    scrollIntoView: (options) => calls.push(options),
  };
};
const view = { innerHeight: 800 };

test("centres a row below the viewport", () => {
  const element = row(1200, 1300);
  revealSelected(element, view);
  assert.deepEqual(element.calls, [{ block: "center" }]);
});

test("centres a row above the viewport", () => {
  const element = row(-200, -100);
  revealSelected(element, view);
  assert.deepEqual(element.calls, [{ block: "center" }]);
});

test("leaves a visible row in place", () => {
  const element = row(300, 400);
  revealSelected(element, view);
  assert.deepEqual(element.calls, []);
});
