// SPDX-License-Identifier: AGPL-3.0-or-later
import assert from "node:assert/strict";
import { test } from "node:test";

import { needsFullLoad } from "./page_fallback.mjs";

const page = (hasTarget) => () => hasTarget;

test("a page without #page-content needs a full load", () => {
  const ctx = { select: "#page-content", swap: "outerHTML", text: "<h1>Debug</h1>" };
  assert.equal(needsFullLoad(ctx, page(false)), true);
});

test("a page with #page-content is swapped", () => {
  const ctx = { select: "#page-content", swap: "outerHTML", text: "<main id=page-content>" };
  assert.equal(needsFullLoad(ctx, page(true)), false);
});

test("a request that swaps nothing is left alone", () => {
  assert.equal(needsFullLoad({ select: "#page-content", swap: "none", text: "x" }, page(false)), false);
  assert.equal(needsFullLoad({ select: "#page-content", swap: "outerHTML", text: "" }, page(false)), false);
});

test("a request with its own target is left alone", () => {
  const ctx = { select: "#dialog", swap: "innerHTML", text: "<form>" };
  assert.equal(needsFullLoad(ctx, page(false)), false);
});
