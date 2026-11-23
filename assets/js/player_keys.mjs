// SPDX-License-Identifier: AGPL-3.0-or-later
// The player's keys, on every page. They act on the dock's player, for audio and video alike:
//
//   p                play or pause; Space stays unbound, since Safari presses a focused button with it
//   Left / Right     back 15 s / ahead 30 s, as the buttons do
//   Shift + arrows   the previous / next chapter
//   u                sound off or on
//   x                fill the screen, for a video
import { AHEAD, BACK, currentChapter } from "./audio_face.mjs";
import { elsewhere } from "./keys.mjs";

const LETTERS = { p: { name: "toggle" }, u: { name: "mute" }, x: { name: "fullscreen" } };

// The player command of a keydown, or null. A held arrow repeats a skip, nothing else repeats.
export function playerKey(event) {
  if (elsewhere(event)) return null;
  // A video in full screen shows the browser's controls, which take the keys.
  if (event.target?.tagName === "VIDEO" && event.target.controls) return null;
  const arrow = { ArrowLeft: -1, ArrowRight: 1 }[event.key];
  if (arrow && event.shiftKey) return event.repeat ? null : { name: "chapter", direction: arrow };
  if (arrow) return { name: "skip", by: arrow < 0 ? BACK : AHEAD };
  if (event.repeat) return null;
  return LETTERS[event.key] ?? null;
}

// The chapter start a chapter key goes to, or null. Ahead skips a start less than a second away,
// the one just reached. Back goes to the current chapter's start; within three seconds of it, to
// the previous chapter's, so a second press steps on.
export function chapterTarget(starts, position, direction) {
  if (direction > 0) return starts.find((start) => start > position + 1) ?? null;
  const index = currentChapter(starts, position);
  if (index < 0) return 0;
  return position - starts[index] < 3 ? (starts[index - 1] ?? 0) : starts[index];
}
