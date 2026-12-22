// SPDX-License-Identifier: AGPL-3.0-or-later
import assert from "node:assert/strict";
import { afterEach, mock, test } from "node:test";

import { READY_TIMEOUT, STATES, YouTubeMedia, connect, errorText, jumped } from "./youtube.mjs";

// A YT.Player stand-in and a media adapter around it; mock timers stand in for the clock.
const setup = ({ start = 0 } = {}) => {
  mock.timers.enable({ apis: ["setInterval"] });
  const calls = [];
  const fake = {
    time: start,
    state: STATES.UNSTARTED,
    getCurrentTime: () => fake.time,
    getDuration: () => 600,
    getPlayerState: () => fake.state,
    muted: false,
    isMuted: () => fake.muted,
    mute: () => (fake.muted = true),
    unMute: () => (fake.muted = false),
    playVideo: () => calls.push("play"),
    pauseVideo: () => calls.push("pause"),
    seekTo: (seconds, allowAhead) => {
      calls.push(["seek", seconds, allowAhead]);
      fake.time = seconds;
    },
  };
  const done = new AbortController();
  const media = new YouTubeMedia(start, done.signal);
  const events = [];
  for (const name of ["play", "pause", "ended", "timeupdate", "seeked"]) {
    media.addEventListener(name, () => events.push(name));
  }
  return { fake, media, calls, events, done, tick: () => mock.timers.tick(1000) };
};

afterEach(() => mock.timers.reset());

test("a jump of more than three seconds between two readings is a seek", () => {
  assert.equal(jumped(10, 12), false);
  assert.equal(jumped(10, 14), true);
  assert.equal(jumped(10, 5), true);
});

test("before the player is ready the media reports the start position, paused", () => {
  const { media } = setup({ start: 42 });
  assert.equal(media.currentTime, 42);
  assert.equal(media.paused, true);
  assert.ok(Number.isNaN(media.duration));
});

test("a ready player names its duration", () => {
  const { media, fake } = setup();
  media.ready(fake);
  assert.equal(media.duration, 600);
});

test("a seek before ready waits for the player", () => {
  const { media, fake, calls } = setup();
  media.currentTime = 30;
  assert.equal(media.currentTime, 30);
  assert.deepEqual(calls, []);
  media.ready(fake);
  assert.deepEqual(calls, [["seek", 30, true]]);
});

test("state changes become media events", () => {
  const { media, fake, events } = setup();
  media.ready(fake);
  media.changed(STATES.PLAYING);
  media.changed(STATES.PAUSED);
  media.changed(STATES.ENDED);
  assert.deepEqual(events, ["play", "pause", "ended"]);
});

test("buffering counts as playing", () => {
  const { media, fake } = setup();
  media.ready(fake);
  fake.state = STATES.BUFFERING;
  assert.equal(media.paused, false);
});

test("each reading sends timeupdate, and a jump seeked", () => {
  const { media, fake, events, tick } = setup();
  media.ready(fake);
  fake.time = 1;
  tick();
  fake.time = 2;
  tick();
  fake.time = 90;
  tick();
  assert.deepEqual(events, ["timeupdate", "timeupdate", "seeked", "timeupdate"]);
});

test("a seek by Sikio sends seeked at once", () => {
  const { media, fake, events, calls } = setup();
  media.ready(fake);
  media.currentTime = 120;
  assert.deepEqual(calls.at(-1), ["seek", 120, true]);
  assert.deepEqual(events, ["seeked"]);
});

test("the sound goes off and on through the player", () => {
  const { media, fake } = setup();
  assert.equal(media.muted, false);
  media.ready(fake);
  media.muted = true;
  assert.equal(fake.muted, true);
  assert.equal(media.muted, true);
  media.muted = false;
  assert.equal(fake.muted, false);
});

test("play and pause go to the player", async () => {
  const { media, fake, calls } = setup();
  media.ready(fake);
  await media.play();
  media.pause();
  assert.deepEqual(calls, ["play", "pause"]);
});

test("the player's signal ends the readings", () => {
  const { media, fake, events, tick, done } = setup();
  media.ready(fake);
  done.abort();
  tick();
  assert.deepEqual(events, []);
});

test("a player gone before it was ready starts no readings", () => {
  const { media, fake, events, tick, done } = setup();
  done.abort();
  media.ready(fake);
  fake.time = 9;
  tick();
  assert.deepEqual(events, []);
});

test("each YouTube error code names its notice", () => {
  const strings = {
    youtubeMissing: "M",
    youtubeBlocked: "B",
    youtubeOrigin: "O",
    youtubeUnplayable: "U",
  };
  assert.equal(errorText(100, strings), "M");
  assert.equal(errorText(101, strings), "B");
  assert.equal(errorText(150, strings), "B");
  assert.equal(errorText(153, strings), "O");
  assert.equal(errorText(5, strings), "U");
});

// connect() with an IFrame API stand-in whose player reports nothing until the test says so.
const connecting = async () => {
  mock.timers.enable({ apis: ["setTimeout"] });
  const said = [];
  const unsaid = [];
  const player = {};
  globalThis.YT = {
    Player: class {
      constructor(iframe, { events }) {
        player.events = events;
      }
    },
  };
  const done = new AbortController();
  const media = { ready: () => {} };
  const notices = {
    say: (text) => said.push(text),
    suggest: (text) => {
      said.push(text);
      return () => unsaid.push(text);
    },
  };
  connect({}, media, { youtubeOrigin: "O", youtubeBlocked: "B" }, notices, done.signal);
  // The API counts as loaded; its player exists after the promise settles.
  await Promise.resolve();
  await Promise.resolve();
  return { said, unsaid, player, done };
};

afterEach(() => delete globalThis.YT);

test("an embed that never gets ready shows the origin notice", async () => {
  const { said } = await connecting();
  mock.timers.tick(READY_TIMEOUT - 1);
  assert.deepEqual(said, []);
  mock.timers.tick(1);
  assert.deepEqual(said, ["O"]);
});

test("an embed that gets ready late takes the origin notice back", async () => {
  const { said, unsaid, player } = await connecting();
  mock.timers.tick(READY_TIMEOUT);
  assert.deepEqual(said, ["O"]);
  player.events.onReady({ target: {} });
  assert.deepEqual(unsaid, ["O"]);
});

test("a reported origin error stays when the embed gets ready", async () => {
  const { unsaid, player } = await connecting();
  mock.timers.tick(READY_TIMEOUT);
  player.events.onError({ data: 153 });
  player.events.onReady({ target: {} });
  assert.deepEqual(unsaid, []);
});

test("a ready embed or a gone dock shows no notice", async () => {
  const ready = await connecting();
  ready.player.events.onReady({ target: {} });
  mock.timers.tick(READY_TIMEOUT);
  assert.deepEqual(ready.said, []);
  mock.timers.reset();
  delete globalThis.YT;

  const gone = await connecting();
  gone.done.abort();
  mock.timers.tick(READY_TIMEOUT);
  assert.deepEqual(gone.said, []);
});

test("an error before ready keeps its own notice", async () => {
  const { said, player } = await connecting();
  player.events.onError({ data: 150 });
  mock.timers.tick(READY_TIMEOUT);
  assert.deepEqual(said, ["B"]);
});
