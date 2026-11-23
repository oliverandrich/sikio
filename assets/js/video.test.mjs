// SPDX-License-Identifier: AGPL-3.0-or-later
import assert from "node:assert/strict";
import { test } from "node:test";

import { SoundSwitch, cappedLevel, isPlaylist, playsHls, stream, toggleFullscreen } from "./video.mjs";

const PLAYLIST = "https://video.example.org/static/streaming-playlists/hls/x/master.m3u8";
const FILM = "https://media.example.org/film.mp4";

// A <video> stand-in; `emptied` counts the resets that end its loading.
const element = (answer = "") => ({
  src: "",
  emptied: 0,
  canPlayType: () => answer,
  removeAttribute(name) {
    if (name === "src") this.src = "";
  },
  load() {
    this.emptied++;
  },
});

// An hls.js stand-in that records what the player asks of it.
const fakeHls = ({ supported = true } = {}) => {
  const made = [];
  class Player {
    static Events = { MANIFEST_PARSED: "parsed", ERROR: "error" };
    static isSupported = () => supported;
    constructor(config) {
      this.config = config;
      this.handlers = {};
      this.calls = [];
      made.push(this);
    }
    on(name, handler) {
      this.handlers[name] = handler;
    }
    loadSource(url) {
      this.calls.push(["load", url]);
    }
    attachMedia(video) {
      this.calls.push(["attach", video]);
    }
    destroy() {
      this.calls.push("destroy");
    }
  }
  return { Player, made, load: () => Promise.resolve(Player) };
};

const settle = () => new Promise((resolve) => setImmediate(resolve));

test("only Apple's engine plays HLS itself", () => {
  assert.equal(playsHls(element("maybe"), "Apple Computer, Inc."), true);
  assert.equal(playsHls(element(""), "Apple Computer, Inc."), false);
  // Chromium answers "maybe" and cannot play it.
  assert.equal(playsHls(element("maybe"), "Google Inc."), false);
});

test("a playlist is named by its path", () => {
  assert.equal(isPlaylist(PLAYLIST), true);
  assert.equal(isPlaylist(`${PLAYLIST}?token=1`), true);
  assert.equal(isPlaylist(FILM), false);
  assert.equal(isPlaylist("not a url"), false);
});

test("the cap is the tallest level up to 1080p", () => {
  assert.equal(cappedLevel([{ height: 480 }, { height: 2160 }, { height: 1080 }, { height: 720 }]), 2);
  assert.equal(cappedLevel([{ height: 2160 }]), -1);
  assert.equal(cappedLevel([]), -1);
});

test("a film and Safari's HLS play by their URL, without hls.js", () => {
  const Hls = () => assert.fail("hls.js loaded");
  const file = element("");
  const stop = stream(file, FILM, { Hls, failed: () => assert.fail("failed") });
  assert.equal(file.src, FILM);
  stop();
  assert.deepEqual([file.src, file.emptied], ["", 1]);
  const safari = element("maybe");
  globalThis.navigator ??= {};
  const vendor = Object.getOwnPropertyDescriptor(globalThis.navigator, "vendor");
  Object.defineProperty(globalThis.navigator, "vendor", { value: "Apple Computer, Inc.", configurable: true });
  try {
    stream(safari, PLAYLIST, { Hls, failed: () => assert.fail("failed") });
  } finally {
    if (vendor) Object.defineProperty(globalThis.navigator, "vendor", vendor);
    else delete globalThis.navigator.vendor;
  }
  assert.equal(safari.src, PLAYLIST);
});

test("other browsers play HLS through hls.js without a worker, capped at 1080p", async () => {
  const fake = fakeHls();
  const video = element("");
  const failed = () => assert.fail("failed");
  const stop = stream(video, PLAYLIST, { Hls: fake.load, failed, start: 95 });
  await settle();
  const [hls] = fake.made;
  assert.equal(video.src, "");
  assert.deepEqual(hls.config, { enableWorker: false, startPosition: 95 });
  assert.deepEqual(hls.calls, [["load", PLAYLIST], ["attach", video]]);
  hls.levels = [{ height: 720 }, { height: 1080 }, { height: 1440 }];
  hls.handlers.parsed();
  assert.equal(hls.autoLevelCapping, 1);
  stop();
  assert.equal(hls.calls.at(-1), "destroy");
  assert.equal(video.emptied, 1);
});

test("a fatal error, a missing MSE or a failed load fails", async () => {
  let failures = 0;
  const failed = () => failures++;
  const fake = fakeHls();
  stream(element(""), PLAYLIST, { Hls: fake.load, failed });
  await settle();
  fake.made[0].handlers.error("error", { fatal: false });
  assert.equal(failures, 0);
  fake.made[0].handlers.error("error", { fatal: true });
  assert.equal(failures, 1);
  stream(element(""), PLAYLIST, { Hls: fakeHls({ supported: false }).load, failed });
  stream(element(""), PLAYLIST, { Hls: () => Promise.reject(new Error("offline")), failed });
  await settle();
  assert.equal(failures, 3);
});

test("a stream stopped before hls.js loaded starts nothing", async () => {
  const fake = fakeHls();
  const stop = stream(element(""), PLAYLIST, { Hls: fake.load, failed: () => assert.fail("failed") });
  stop();
  await settle();
  assert.equal(fake.made.length, 0);
});

test("full screen enters, leaves, and falls back to iOS's own call", () => {
  const calls = [];
  const video = { requestFullscreen: () => (calls.push("enter"), Promise.resolve()) };
  toggleFullscreen(video, { fullscreenElement: null });
  toggleFullscreen(video, { fullscreenElement: video, exitFullscreen: () => (calls.push("exit"), Promise.resolve()) });
  toggleFullscreen({ webkitEnterFullscreen: () => calls.push("ios") }, { fullscreenElement: null });
  // Before metadata iOS throws; the press does nothing.
  toggleFullscreen({ webkitEnterFullscreen: () => { throw new Error("InvalidStateError"); } }, {});
  assert.deepEqual(calls, ["enter", "exit", "ios"]);
});

// A media element stand-in with the properties the switch carries over.
class FakeMedia extends EventTarget {
  constructor({ readyState = 1, time = 0, paused = true } = {}) {
    super();
    Object.assign(this, { readyState, currentTime: time, paused, playbackRate: 1, defaultPlaybackRate: 1 });
    Object.assign(this, { muted: false, duration: 60, src: "", calls: [], removed: false });
  }
  play() {
    this.paused = false;
    this.calls.push("play");
    this.dispatchEvent(new Event("play"));
    return Promise.resolve();
  }
  pause() {
    this.paused = true;
    this.calls.push("pause");
    this.dispatchEvent(new Event("pause"));
  }
  after(element) {
    this.calls.push(["after", element]);
  }
  removeAttribute(name) {
    if (name === "src") this.src = "";
  }
  load() {
    this.calls.push("load");
  }
  remove() {
    this.removed = true;
  }
}

const switchSetup = ({ video = new FakeMedia({ time: 42, paused: false }) } = {}) => {
  const done = new AbortController();
  const audio = new FakeMedia({ readyState: 0 });
  const media = new SoundSwitch(video, "https://video.example.org/audio-0.mp4", done.signal, () => audio);
  const events = [];
  for (const name of ["play", "pause", "timeupdate"]) media.addEventListener(name, () => events.push(name));
  return { video, audio, media, events, done };
};

test("the switch passes the video's state and events through", () => {
  const { video, media, events } = switchSetup();
  assert.equal(media.currentTime, 42);
  media.currentTime = 10;
  assert.equal(video.currentTime, 10);
  video.dispatchEvent(new Event("timeupdate"));
  assert.deepEqual(events, ["timeupdate"]);
  assert.equal(media.sound, false);
});

test("sound only plays the audio file at the video's place, rate and state", () => {
  const { video, audio, media, events } = switchSetup();
  video.playbackRate = 1.5;
  video.muted = true;
  assert.equal(media.toggle(), true);
  // The switch pauses the video without a pause of playback.
  assert.deepEqual(events, ["play"]);
  assert.equal(audio.src, "https://video.example.org/audio-0.mp4");
  assert.deepEqual(video.calls.at(-1), ["after", audio]);
  assert.deepEqual([audio.playbackRate, audio.defaultPlaybackRate, audio.muted], [1.5, 1.5, true]);
  // Within the click, which iOS needs to play a new element; the place applies before metadata.
  assert.equal(audio.currentTime, 42);
  assert.equal(audio.paused, false);
  audio.dispatchEvent(new Event("timeupdate"));
  video.dispatchEvent(new Event("timeupdate"));
  assert.deepEqual(events, ["play", "timeupdate"]);
});

test("a second switch before the audio loaded keeps the place and playback", () => {
  const { video, media } = switchSetup();
  media.toggle();
  media.toggle();
  assert.equal(video.currentTime, 42);
  assert.equal(video.paused, false);
});

test("switching back drops the audio and resumes the loaded video at once", () => {
  const { video, audio, media } = switchSetup();
  media.toggle();
  audio.dispatchEvent(new Event("loadedmetadata"));
  audio.currentTime = 50;
  assert.equal(media.toggle(), false);
  assert.equal(audio.removed, true);
  assert.equal(audio.src, "");
  assert.equal(video.currentTime, 50);
  assert.equal(video.paused, false);
});

test("a paused video switches to paused sound", () => {
  const { audio, media } = switchSetup({ video: new FakeMedia({ time: 5 }) });
  media.toggle();
  assert.equal(audio.currentTime, 5);
  assert.equal(audio.paused, true);
});

test("the end of the player drops the audio", () => {
  const { audio, media, done, events } = switchSetup();
  media.toggle();
  events.length = 0;
  done.abort();
  assert.equal(audio.removed, true);
  audio.dispatchEvent(new Event("timeupdate"));
  assert.deepEqual(events, []);
});
