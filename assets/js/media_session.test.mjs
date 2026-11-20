// SPDX-License-Identifier: AGPL-3.0-or-later
import assert from "node:assert/strict";
import { test } from "node:test";

import { actions, announce } from "./media_session.mjs";

const audio = (currentTime = 50) => ({
  currentTime,
  duration: 100,
  playbackRate: 1,
  addEventListener() {},
});

test("skips use the offset the system asks for, else 15 and 30 seconds", () => {
  const media = audio();
  const handlers = actions(media, () => 100);
  handlers.seekbackward({});
  assert.equal(media.currentTime, 35);
  handlers.seekforward({ seekOffset: 10 });
  assert.equal(media.currentTime, 45);
  handlers.seekforward({});
  assert.equal(media.currentTime, 75);
  handlers.seekbackward({ seekOffset: 5 });
  assert.equal(media.currentTime, 70);
  handlers.seekto({ seekTime: 12 });
  assert.equal(media.currentTime, 12);
});

test("the announcement names the entry and withdraws every action", () => {
  const set = new Map();
  const session = {
    metadata: null,
    setActionHandler: (action, handler) => {
      if (action === "seekto") throw new TypeError("unknown action");
      set.set(action, handler);
    },
  };
  const browser = {
    navigator: { mediaSession: session },
    MediaMetadata: class {
      constructor(info) {
        Object.assign(this, info);
      }
    },
    location: { href: "https://sikio.example/inbox/" },
  };
  const done = new AbortController();
  announce(
    audio(),
    { title: "Episode", source: "Show", artwork: "/pictures/x" },
    () => 100,
    done.signal,
    browser,
  );
  assert.equal(session.metadata.title, "Episode");
  assert.equal(session.metadata.artist, "Show");
  assert.deepEqual(session.metadata.artwork, [{ src: "https://sikio.example/pictures/x" }]);
  assert.equal(typeof set.get("play"), "function");
  done.abort();
  assert.equal(session.metadata, null);
  assert.equal(set.get("play"), null);
});

test("the position state takes the feed's length while the media names none", () => {
  const states = [];
  const listeners = {};
  const media = {
    ...audio(20),
    duration: Infinity,
    addEventListener: (name, listener) => (listeners[name] = listener),
  };
  const browser = {
    navigator: {
      mediaSession: { setActionHandler() {}, setPositionState: (state) => states.push(state) },
    },
    MediaMetadata: class {},
    location: { href: "https://sikio.example/" },
  };
  announce(media, {}, () => 100, new AbortController().signal, browser);
  listeners.play();
  assert.deepEqual(states, [{ duration: 100, position: 20, playbackRate: 1 }]);
});

test("without a Media Session nothing is announced", () => {
  assert.equal(announce(audio(), {}, () => 100, new AbortController().signal, {}), undefined);
});
