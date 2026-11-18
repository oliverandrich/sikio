// SPDX-License-Identifier: AGPL-3.0-or-later
import assert from "node:assert/strict";
import { beforeEach, test } from "node:test";

// A document whose querySelectorAll answers from a list the test controls.
let elements;
globalThis.document = { querySelectorAll: (selector) => elements.filter((e) => e.matches === selector) };

let fresh = 0;
async function load() {
  // Each test gets its own registry; the module keeps its state at module level.
  fresh += 1;
  return import(`./behaviors.mjs?test=${fresh}`);
}

function element(selector) {
  return { matches: selector, isConnected: true };
}

beforeEach(() => {
  elements = [];
});

test("register mounts the elements already on the page", async () => {
  const { register } = await load();
  const player = element("[data-player]");
  elements.push(player);
  const mounted = [];
  register("[data-player]", { mount: (e) => mounted.push(e) });
  assert.deepEqual(mounted, [player]);
});

test("update mounts new matches once", async () => {
  const { register, update } = await load();
  const mounted = [];
  register("[data-player]", { mount: (e) => mounted.push(e) });
  const player = element("[data-player]");
  elements.push(player);
  update();
  update();
  assert.deepEqual(mounted, [player]);
});

test("update unmounts elements that left the document", async () => {
  const { register, update } = await load();
  const player = element("[data-player]");
  elements.push(player);
  const unmounted = [];
  register("[data-player]", { mount: () => {}, unmount: (e) => unmounted.push(e) });
  player.isConnected = false;
  elements = [];
  update();
  assert.deepEqual(unmounted, [player]);
  update();
  assert.deepEqual(unmounted, [player], "an element unmounts once");
});

test("an element can carry several behaviours", async () => {
  const { register } = await load();
  const both = element("[data-both]");
  elements.push(both);
  const calls = [];
  register("[data-both]", { mount: () => calls.push("first") });
  register("[data-both]", { mount: () => calls.push("second") });
  assert.deepEqual(calls, ["first", "second"]);
});
