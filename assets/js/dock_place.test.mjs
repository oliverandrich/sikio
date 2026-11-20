// SPDX-License-Identifier: AGPL-3.0-or-later
import assert from "node:assert/strict";
import { test } from "node:test";

import { placement, stickMargin } from "./dock_place.mjs";

test("the detail of the playing entry pins the player", () => {
  assert.equal(placement({ wide: true, shown: "7", playing: "7" }), "pinned");
  assert.equal(placement({ wide: false, shown: "7", playing: "7" }), "pinned");
});

test("elsewhere a wide screen shows a compact window and a narrow one a floating capsule", () => {
  assert.equal(placement({ wide: true, shown: "8", playing: "7" }), "compact");
  assert.equal(placement({ wide: true, shown: null, playing: "7" }), "compact");
  assert.equal(placement({ wide: false, shown: null, playing: "7" }), "floating");
});

test("the sticking edge is the column's top from lg and the top bar's bottom below", () => {
  assert.equal(stickMargin({ wide: true, bar: 56, viewport: 800, column: 800 }), -800);
  assert.equal(stickMargin({ wide: false, bar: 56, viewport: 800, column: 0 }), -744);
});
