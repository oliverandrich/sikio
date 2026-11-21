// SPDX-License-Identifier: AGPL-3.0-or-later
import assert from "node:assert/strict";
import { test } from "node:test";

import { createReporter } from "./reporter.mjs";

// A reporter whose requests wait for `answer()`; `clock` and `timers` stand in for time.
const setup = ({ position = 10, duration = 100, sequence = 0 } = {}) => {
  const sent = [];
  const timers = [];
  const events = [];
  const clock = { now: 0 };
  const media = { position, duration };
  const reporter = createReporter({
    read: () => ({ ...media }),
    send: (sample) =>
      new Promise((resolve, reject) => sent.push({ sample, resolve, reject })),
    onStale: () => events.push("stale"),
    onEnded: () => events.push("ended"),
    onTrouble: (trouble) => events.push(trouble ? "trouble" : "fine"),
    now: () => clock.now,
    later: (callback, delay) => timers.push({ callback, delay }),
    sequence,
  });
  const answer = async (status) => {
    sent.at(-1).resolve(status);
    await new Promise((resolve) => setImmediate(resolve));
  };
  const fail = async () => {
    sent.at(-1).reject(new TypeError("offline"));
    await new Promise((resolve) => setImmediate(resolve));
  };
  return { reporter, sent, timers, events, clock, media, answer, fail };
};

test("a save sends the position with a rising sequence", async () => {
  const { reporter, sent, answer, clock, media } = setup();
  reporter.save();
  assert.deepEqual(sent[0].sample, { sequence: 1, position: 10, duration: 100, ended: false });
  await answer(204);
  clock.now = 5000;
  media.position = 20;
  reporter.save();
  assert.equal(sent[1].sample.sequence, 2);
  assert.equal(sent[1].sample.position, 20);
});

test("a rejoined player counts on from the stored sequence", () => {
  const { reporter, sent } = setup({ sequence: 7 });
  reporter.save();
  assert.equal(sent[0].sample.sequence, 8);
});

test("saves come at most every five seconds unless forced", async () => {
  const { reporter, sent, answer, clock } = setup();
  reporter.save();
  await answer(204);
  clock.now = 4999;
  reporter.save();
  assert.equal(sent.length, 1);
  reporter.save({ force: true });
  assert.equal(sent.length, 2);
});

test("one save is in flight; the newest waiting sample follows it", async () => {
  const { reporter, sent, answer, media } = setup();
  reporter.save();
  media.position = 20;
  reporter.save({ force: true });
  media.position = 30;
  reporter.save({ force: true });
  assert.equal(sent.length, 1);
  await answer(204);
  assert.equal(sent.length, 2);
  assert.equal(sent[1].sample.position, 30);
  assert.equal(sent[1].sample.sequence, 2);
});

test("an unknown duration or an unready player sends no duration or nothing", () => {
  const { reporter, sent, media } = setup({ duration: Number.NaN });
  reporter.save();
  assert.equal(sent[0].sample.duration, null);
  media.position = Number.NaN;
  reporter.save({ force: true });
  assert.equal(sent.length, 1);
});

test("a conflict stops the reporter", async () => {
  const { reporter, sent, events, answer } = setup();
  reporter.save();
  await answer(409);
  assert.deepEqual(events, ["stale"]);
  reporter.save({ force: true });
  assert.equal(sent.length, 1);
});

test("a session that a mark ended stops the reporter without a takeover", async () => {
  const { reporter, sent, events, answer } = setup();
  reporter.save();
  await answer(410);
  assert.deepEqual(events, ["ended"]);
  reporter.save({ force: true });
  assert.equal(sent.length, 1);
});

test("failures retry with backoff and report trouble from the third", async () => {
  const { reporter, sent, timers, events, fail, answer } = setup();
  reporter.save();
  await fail();
  timers.shift().callback();
  await answer(500);
  assert.deepEqual(events, []);
  timers.shift().callback();
  await fail();
  assert.deepEqual(events, ["trouble"]);
  assert.equal(timers[0].delay, 8000);
  timers.shift().callback();
  await answer(204);
  assert.deepEqual(events, ["trouble", "fine"]);
  assert.deepEqual(
    sent.map((each) => each.sample.sequence),
    [1, 2, 3, 4],
  );
});

test("the backoff waits twice as long each time, up to a minute", async () => {
  const { reporter, timers, fail } = setup();
  reporter.save();
  const delays = [];
  for (let tries = 0; tries < 7; tries += 1) {
    await fail();
    const timer = timers.shift();
    delays.push(timer.delay);
    timer.callback();
  }
  assert.deepEqual(delays, [2000, 4000, 8000, 16000, 32000, 60000, 60000]);
});

test("the last sample takes the next sequence and ends the reporter", async () => {
  const { reporter, sent, answer } = setup();
  reporter.save();
  await answer(204);
  assert.deepEqual(reporter.last({ ended: true }), {
    sequence: 2,
    position: 10,
    duration: 100,
    ended: true,
  });
  reporter.save({ force: true });
  assert.equal(sent.length, 1);
});

test("a beacon's sample outruns a save in flight without a false conflict", async () => {
  const { reporter, events, answer } = setup();
  reporter.save();
  assert.equal(reporter.beacon().sequence, 2);
  await answer(409);
  assert.deepEqual(events, []);
});
