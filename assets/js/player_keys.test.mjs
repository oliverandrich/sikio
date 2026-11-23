// SPDX-License-Identifier: AGPL-3.0-or-later
import assert from "node:assert/strict";
import { test } from "node:test";

import { chapterTarget, playerKey } from "./player_keys.mjs";

const key = (name, { target = {}, repeat = false, ...modifiers } = {}) => ({
  key: name,
  repeat,
  target: { tagName: "DIV", closest: () => null, ...target },
  ...modifiers,
});

test("the player keys", () => {
  assert.deepEqual(playerKey(key("p")), { name: "toggle" });
  assert.deepEqual(playerKey(key("ArrowLeft")), { name: "skip", by: -15 });
  assert.deepEqual(playerKey(key("ArrowRight")), { name: "skip", by: 30 });
  assert.deepEqual(playerKey(key("ArrowLeft", { shiftKey: true })), { name: "chapter", direction: -1 });
  assert.deepEqual(playerKey(key("ArrowRight", { shiftKey: true })), { name: "chapter", direction: 1 });
  assert.deepEqual(playerKey(key("u")), { name: "mute" });
  assert.deepEqual(playerKey(key("x")), { name: "fullscreen" });
  assert.equal(playerKey(key("j")), null);
  assert.equal(playerKey(key(" ")), null);
});

test("held arrows repeat skips, but not chapters or toggles", () => {
  assert.deepEqual(playerKey(key("ArrowRight", { repeat: true })), { name: "skip", by: 30 });
  assert.equal(playerKey(key("ArrowRight", { repeat: true, shiftKey: true })), null);
  assert.equal(playerKey(key("p", { repeat: true })), null);
});

test("keys with a modifier, in a field or in a dialog are not the player's", () => {
  assert.equal(playerKey(key("p", { metaKey: true })), null);
  assert.equal(playerKey(key("ArrowLeft", { altKey: true })), null);
  assert.equal(playerKey(key("ArrowLeft", { target: { tagName: "INPUT" } })), null);
  assert.equal(playerKey(key("p", { target: { isContentEditable: true } })), null);
  assert.equal(playerKey(key("p", { target: { closest: () => ({}) } })), null);
});

test("the next chapter starts after the position", () => {
  const starts = [0, 60, 300];
  assert.equal(chapterTarget(starts, 70, 1), 300);
  assert.equal(chapterTarget(starts, 58, 1), 60);
  // A start less than a second ahead is the one just reached; the key goes on to the next.
  assert.equal(chapterTarget(starts, 59.5, 1), 300);
  assert.equal(chapterTarget(starts, 300, 1), null);
});

test("back goes to this chapter's start, or the previous one just after a start", () => {
  const starts = [0, 60, 300];
  assert.equal(chapterTarget(starts, 100, -1), 60);
  assert.equal(chapterTarget(starts, 61, -1), 0);
  assert.equal(chapterTarget(starts, 1, -1), 0);
  assert.equal(chapterTarget([30, 60], 10, -1), 0);
});

test("a video in full screen keeps its keys for the browser's controls", () => {
  assert.equal(playerKey(key("ArrowRight", { target: { tagName: "VIDEO", controls: true } })), null);
  const inline = key("p", { target: { tagName: "VIDEO", controls: false } });
  assert.deepEqual(playerKey(inline), { name: "toggle" });
});
