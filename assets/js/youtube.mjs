// SPDX-License-Identifier: AGPL-3.0-or-later
// A YouTube embed as a media element. YouTubeMedia offers what player.mjs and the reporter read
// from an <audio>: currentTime, duration, paused, muted, play(), pause() and the events play, pause,
// ended, timeupdate and seeked. The IFrame API reports no position by event, so the adapter
// reads it once a second until the player's signal aborts.

export const STATES = { UNSTARTED: -1, ENDED: 0, PLAYING: 1, PAUSED: 2, BUFFERING: 3, CUED: 5 };
const API = "https://www.youtube.com/iframe_api";
const API_TIMEOUT = 15000;
// An embed whose `origin` does not match the page never calls onReady, yet plays.
export const READY_TIMEOUT = 15000;

// Between two readings a second apart, more than three seconds is a seek: from the embed's own
// controls, a key or a chapter. At 2× a second of playback moves two.
export function jumped(previous, position) {
  return Math.abs(position - previous) > 3;
}

// The notice for an IFrame API error code, from the dock's data attributes.
export function errorText(code, dataset) {
  if (code === 100) return dataset.youtubeMissing;
  if (code === 101 || code === 150) return dataset.youtubeBlocked;
  if (code === 153) return dataset.youtubeOrigin;
  return dataset.youtubeUnplayable;
}

export class YouTubeMedia extends EventTarget {
  #player = null;
  #start;
  #seek = null;
  #previous;
  #timer = null;
  #signal;

  constructor(start, signal) {
    super();
    this.#start = start;
    this.#previous = start;
    this.#signal = signal;
    signal.addEventListener("abort", () => clearInterval(this.#timer));
  }

  // The player is ready: a waiting seek applies, and the readings begin. The dock may have
  // gone before the API loaded.
  ready(player) {
    if (this.#signal.aborted) return;
    this.#player = player;
    if (this.#seek !== null) player.seekTo(this.#seek, true);
    this.#seek = null;
    this.#previous = player.getCurrentTime();
    this.#timer = setInterval(() => this.#read(), 1000);
  }

  // A state from the API's onStateChange.
  changed(state) {
    const name = { [STATES.PLAYING]: "play", [STATES.PAUSED]: "pause", [STATES.ENDED]: "ended" }[
      state
    ];
    if (name) this.#emit(name);
  }

  get currentTime() {
    if (!this.#player) return this.#seek ?? this.#start;
    return this.#player.getCurrentTime();
  }

  // Before the player is ready a seek waits; the IFrame API takes seeks only after onReady.
  set currentTime(seconds) {
    if (!this.#player) {
      this.#seek = seconds;
      return;
    }
    this.#player.seekTo(seconds, true);
    this.#previous = seconds;
    this.#emit("seeked");
  }

  get duration() {
    const length = this.#player?.getDuration() ?? 0;
    return length > 0 ? length : Number.NaN;
  }

  get paused() {
    const state = this.#player?.getPlayerState();
    return state !== STATES.PLAYING && state !== STATES.BUFFERING;
  }

  get muted() {
    return this.#player?.isMuted() ?? false;
  }

  set muted(off) {
    if (off) this.#player?.mute();
    else this.#player?.unMute();
  }

  play() {
    this.#player?.playVideo();
    return Promise.resolve();
  }

  pause() {
    this.#player?.pauseVideo();
  }

  #read() {
    const position = this.#player.getCurrentTime();
    if (jumped(this.#previous, position)) this.#emit("seeked");
    this.#previous = position;
    this.#emit("timeupdate");
  }

  #emit(name) {
    this.dispatchEvent(new Event(name));
  }
}

let loading = null;

// The IFrame API, loaded once; it rejects after a timeout or a failed load.
export function loadYouTube() {
  if (globalThis.YT?.Player) return Promise.resolve(globalThis.YT);
  loading ??= new Promise((resolve, reject) => {
    const script = document.createElement("script");
    const fail = () => {
      clearTimeout(timer);
      script.remove();
      loading = null;
      reject(new Error("The YouTube player did not load."));
    };
    const timer = setTimeout(fail, API_TIMEOUT);
    window.onYouTubeIframeAPIReady = () => {
      clearTimeout(timer);
      resolve(window.YT);
    };
    script.src = API;
    script.referrerPolicy = "strict-origin-when-cross-origin";
    script.onerror = fail;
    document.head.append(script);
  });
  return loading;
}

// Connects an embed to a YouTubeMedia until `signal` aborts. `say` shows a notice from the
// dock's data attributes; `suggest` shows a guess and returns the function that takes it back.
// Without onReady within READY_TIMEOUT no progress could be saved; on a slow line it may still
// follow.
export function connect(iframe, media, dataset, { say, suggest }, signal) {
  loadYouTube().then(
    (YT) => {
      if (signal.aborted) return;
      let retract = () => {};
      const silent = setTimeout(() => {
        retract = suggest(dataset.youtubeOrigin);
      }, READY_TIMEOUT);
      signal.addEventListener("abort", () => clearTimeout(silent));
      new YT.Player(iframe, {
        events: {
          onReady: (event) => {
            clearTimeout(silent);
            retract();
            // Some videos show captions despite cc_load_policy=0; the CC button brings them back.
            event.target.unloadModule?.("captions");
            media.ready(event.target);
          },
          onStateChange: (event) => media.changed(event.data),
          onError: (event) => {
            clearTimeout(silent);
            // The error is no guess, even when its notice reads the same.
            retract = () => {};
            say(errorText(event.data, dataset));
          },
        },
      });
    },
    () => say(dataset.youtubeUnavailable),
  );
}
