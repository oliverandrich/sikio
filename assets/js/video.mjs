// SPDX-License-Identifier: AGPL-3.0-or-later
// A PeerTube or Mediathek video in the dock's <video>. A video file plays by its URL. An HLS
// playlist plays natively in Safari; other browsers play it through hls.js, loaded on first use.

// The tallest rendition hls.js picks; taller ones cost bandwidth without a visible gain.
export const MAX_HEIGHT = 1080;

// Whether the browser plays HLS itself. Chromium answers "maybe" for the type but cannot play
// it, so only Apple's engine counts.
export function playsHls(video, vendor = globalThis.navigator?.vendor ?? "") {
  return vendor.startsWith("Apple") && Boolean(video.canPlayType("application/vnd.apple.mpegurl"));
}

export function isPlaylist(url) {
  try {
    return new URL(url).pathname.endsWith(".m3u8");
  } catch {
    return false;
  }
}

// The index of the tallest level up to MAX_HEIGHT, or -1 for no cap when none fits.
export function cappedLevel(levels) {
  let chosen = -1;
  levels.forEach((level, index) => {
    if (level.height <= MAX_HEIGHT && (chosen < 0 || level.height > levels[chosen].height)) {
      chosen = index;
    }
  });
  return chosen;
}

// Gives the video its source and calls `failed` when it cannot play. Returns a function that
// stops the stream. `Hls` returns a promise of the hls.js class, called for HLS outside Safari
// alone. hls.js starts at `start` seconds, since it replaces the element's source.
export function stream(video, src, { Hls, failed, start = 0 }) {
  // A detached video keeps loading its stream until it has no source.
  const empty = () => {
    video.removeAttribute("src");
    video.load();
  };
  if (!isPlaylist(src) || playsHls(video)) {
    video.src = src;
    return empty;
  }
  let hls = null;
  let stopped = false;
  Hls()
    .then((Player) => {
      if (stopped) return;
      if (!Player.isSupported()) {
        failed();
        return;
      }
      // The content security policy admits no blob: workers, so hls.js runs on the page.
      hls = new Player({ enableWorker: false, startPosition: start });
      hls.on(Player.Events.MANIFEST_PARSED, () => {
        hls.autoLevelCapping = cappedLevel(hls.levels);
      });
      hls.on(Player.Events.ERROR, (_event, data) => data.fatal && failed());
      hls.loadSource(src);
      hls.attachMedia(video);
    })
    .catch(failed);
  return () => {
    stopped = true;
    hls?.destroy();
    empty();
  };
}

// Toggles full screen for the video. iOS knows only webkitEnterFullscreen, which throws before
// the video's metadata loaded.
export function toggleFullscreen(video, doc = globalThis.document) {
  if (doc.fullscreenElement) {
    doc.exitFullscreen?.().catch(() => {});
  } else if (video.requestFullscreen) {
    video.requestFullscreen().catch(() => {});
  } else {
    try {
      video.webkitEnterFullscreen?.();
    } catch {
      // Without metadata iOS refuses; the next press after loading succeeds.
    }
  }
}

// The media events the dock's code listens to.
const EVENTS = [
  "play",
  "pause",
  "ended",
  "timeupdate",
  "seeked",
  "loadedmetadata",
  "durationchange",
  "ratechange",
  "volumechange",
  "error",
];

// The dock's video and, for sound only, an <audio> of its audio-only file, as one media element.
// iOS keeps an audio element playing in the background, but not a video element. The video
// keeps its stream while the audio plays, so switching back loads nothing new.
export class SoundSwitch extends EventTarget {
  #video;
  #src;
  #create;
  #audio = null;
  #forwarding = null;

  constructor(video, src, signal, create = () => globalThis.document.createElement("audio")) {
    super();
    this.#video = video;
    this.#src = src;
    this.#create = create;
    this.#forward(video);
    signal.addEventListener("abort", () => {
      this.#forwarding.abort();
      this.#dropAudio();
    });
  }

  get #current() {
    return this.#audio ?? this.#video;
  }

  // Whether sound only is on.
  get sound() {
    return this.#audio !== null;
  }

  get currentTime() {
    return this.#current.currentTime;
  }
  set currentTime(seconds) {
    this.#current.currentTime = seconds;
  }
  get duration() {
    return this.#current.duration;
  }
  get paused() {
    return this.#current.paused;
  }
  get playbackRate() {
    return this.#current.playbackRate;
  }
  set playbackRate(rate) {
    this.#current.playbackRate = rate;
  }
  get defaultPlaybackRate() {
    return this.#current.defaultPlaybackRate;
  }
  set defaultPlaybackRate(rate) {
    this.#current.defaultPlaybackRate = rate;
  }
  get muted() {
    return this.#current.muted;
  }
  set muted(value) {
    this.#current.muted = value;
  }
  play() {
    return this.#current.play();
  }
  pause() {
    this.#current.pause();
  }

  // Switches between video and sound at the same place, rate, mute and play state. Returns
  // whether sound only is on now.
  toggle() {
    const from = this.#current;
    const { currentTime, playbackRate, muted } = from;
    const playing = !from.paused;
    // The pause of the switch is no pause of playback.
    this.#forwarding.abort();
    from.pause();
    if (this.#audio) {
      this.#dropAudio();
    } else {
      this.#audio = this.#create();
      this.#audio.preload = "metadata";
      this.#audio.src = this.#src;
      // In the document, so tests and the browser's media tools find it.
      this.#video.after(this.#audio);
    }
    const to = this.#current;
    this.#forward(to);
    // A new source resets the rate to the default one.
    to.defaultPlaybackRate = playbackRate;
    to.playbackRate = playbackRate;
    to.muted = muted;
    // Before metadata the place becomes the start position, which the element reports at once.
    to.currentTime = currentTime;
    // Within the click: iOS plays a new element only in a user gesture.
    if (playing) to.play().catch(() => {});
    return this.sound;
  }

  #forward(element) {
    this.#forwarding = new AbortController();
    const { signal } = this.#forwarding;
    for (const name of EVENTS) {
      element.addEventListener(name, () => this.dispatchEvent(new Event(name)), { signal });
    }
  }

  // A detached audio element keeps loading and playing until it has no source.
  #dropAudio() {
    if (!this.#audio) return;
    this.#audio.pause();
    this.#audio.removeAttribute("src");
    this.#audio.load();
    this.#audio.remove();
    this.#audio = null;
  }
}
