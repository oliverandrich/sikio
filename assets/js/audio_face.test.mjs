// SPDX-License-Identifier: AGPL-3.0-or-later
import assert from "node:assert/strict";
import { test } from "node:test";

import {
  chapterAt,
  clock,
  currentChapter,
  left,
  nextSpeed,
  paint,
  placeMarks,
  skipped,
  speedLabel,
  where,
} from "./audio_face.mjs";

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

// A face stand-in: marks with data-at and data-title, and parts by name.
const face = (marks = []) => {
  const make = (dataset = {}) => ({
    dataset,
    textContent: "",
    hidden: false,
    style: { values: {}, setProperty(name, value) { this.values[name] = value; } },
    attributes: {},
    setAttribute(name, value) { this.attributes[name] = value; },
  });
  const listed = marks.map(([at, title]) => make({ at: String(at), title }));
  const parts = { seek: make(), bar: make(), elapsed: make(), left: make(), chapter: make() };
  return {
    listed,
    parts,
    dataset: { positionOf: "{position} of {duration}" },
    querySelector: (selector) => parts[selector.match(/data-audio-(\w+)/)[1]],
    querySelectorAll: () => listed,
  };
};

test("the chapter is the last one begun", () => {
  const sample = face([[0, "Intro"], [60, "News"]]);
  assert.equal(chapterAt(sample, 59), "Intro");
  assert.equal(chapterAt(sample, 60), "News");
  assert.equal(chapterAt(face(), 10), "");
});

test("marks take their place once the length is known; the ends show none", () => {
  const sample = face([[0, "Intro"], [150, "News"], [600, "After"]]);
  placeMarks(sample, 600);
  assert.deepEqual(
    sample.listed.map((mark) => [mark.style.values["--at"], mark.hidden]),
    [["0", true], ["0.25", false], ["1", true]],
  );
  placeMarks(sample, Number.NaN);
  assert.equal(sample.listed[1].style.values["--at"], "0.25");
});

test("painting writes the times, the chapter, played marks, the share and the spoken value", () => {
  const sample = face([[0, "Intro"], [60, "News"], [300, "Talk"]]);
  paint(sample, 90, 600);
  const { parts, listed } = sample;
  assert.deepEqual(
    [parts.elapsed.textContent, parts.left.textContent, parts.chapter.textContent],
    ["1:30", "−8:30", "News"],
  );
  assert.deepEqual(
    listed.map((mark) => "played" in mark.dataset),
    [true, true, false],
  );
  assert.equal(parts.bar.style.values["--share"], "0.15");
  assert.equal(parts.seek.attributes["aria-valuetext"], "1:30 of 10:00, News");
});

test("while the pointer hovers the bar, the label keeps the hovered chapter", () => {
  const sample = face([[0, "Intro"], [60, "News"]]);
  sample.parts.chapter.dataset.hovered = "";
  sample.parts.chapter.textContent = "Intro";
  paint(sample, 90, 600);
  assert.equal(sample.parts.chapter.textContent, "Intro");
});

test("the current chapter is the last one begun", () => {
  const starts = [0, 60, 300];
  assert.equal(currentChapter(starts, 0), 0);
  assert.equal(currentChapter(starts, 59.9), 0);
  assert.equal(currentChapter(starts, 60), 1);
  assert.equal(currentChapter(starts, 4000), 2);
});

test("before the first chapter none is current", () => {
  assert.equal(currentChapter([10, 60], 5), -1);
  assert.equal(currentChapter([], 5), -1);
});
