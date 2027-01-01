// SPDX-License-Identifier: AGPL-3.0-or-later
// The player in #player-dock. The dock sits outside the swap target, so navigation keeps it
// playing. The entry and its session stay in sessionStorage; after a reload, GET /player/
// brings the dock back paused while that session still owns the entry.
import { bindCue } from "./audio_cue.mjs";
import { bindFace, skipped } from "./audio_face.mjs";
import { markChapter } from "./chapters.mjs";
import { chapterTarget, playerKey } from "./player_keys.mjs";
import { csrfToken } from "./csrf.mjs";
import { announce } from "./media_session.mjs";
import { createViews, postView } from "./peertube_views.mjs";
import { SoundSwitch, stream, toggleFullscreen } from "./video.mjs";
import { YouTubeMedia, connect } from "./youtube.mjs";
import { createReporter } from "./reporter.mjs";

const KEY = "sikio:player";

// sessionStorage can be missing or refuse access, as in private windows of some browsers.
const storage = {
  read() {
    try {
      return JSON.parse(globalThis.sessionStorage?.getItem(KEY) ?? "null");
    } catch {
      return null;
    }
  },
  write(value) {
    try {
      if (value) globalThis.sessionStorage?.setItem(KEY, JSON.stringify(value));
      else globalThis.sessionStorage?.removeItem(KEY);
    } catch {
      // Without storage, a reload only loses the paused dock.
    }
  },
};

// Where a player starts and the sequence it counts on from: what the dock rendered, or the last
// beacon of the same session when that is newer. A beacon may reach the server after it rendered
// the dock; the rendered position would then overwrite the beacon's.
export function resume(dataset, stored) {
  const rendered = { sequence: Number(dataset.sequence) || 0, position: Number(dataset.position) || 0 };
  const newer = stored?.session === dataset.session && Number(stored.sequence) > rendered.sequence;
  return newer ? { sequence: Number(stored.sequence), position: Number(stored.position) || 0 } : rendered;
}

// Request fields without the empty ones.
export function fields(values) {
  return Object.fromEntries(
    Object.entries(values).filter(([, value]) => value !== null && value !== undefined),
  );
}

// What the dock does with a playback event of the account, from sikio.live.playback(): its own
// session, another entry and a state older than the dock change nothing. Another session took
// the entry over; a mark by hand ended the session, and the dock moves on through next, whose
// answer depends on the mark.
export function follow(dock, state) {
  if (String(state.entry) !== dock.entry || state.session === dock.session) return null;
  if (state.updated < Number(dock.updated)) return null;
  return state.session ? "interrupt" : "next";
}

const asForm = (values) => new URLSearchParams(fields(values));

const dockAjax = (method, url, values = {}) =>
  globalThis.htmx.ajax(method, url, {
    source: "#player-dock",
    target: "#player-dock",
    swap: "innerHTML",
    values: fields(values),
  });

// The controls of the player in the dock; #player is unique.
let current = null;

export function mountPlayer(player) {
  // A podcast plays in an <audio>, a PeerTube or Mediathek video in a <video> that SoundSwitch
  // wraps, a YouTube video in an embed that YouTubeMedia wraps.
  const audio = player.querySelector("audio");
  const video = player.querySelector("video");
  const embed = player.querySelector("iframe");
  if (!audio && !video && !embed) return;
  const { sequence, position } = resume(player.dataset, storage.read());
  // Every listener and reading ends with the player; unmount aborts them together.
  const done = new AbortController();
  const { signal } = done;
  const youtube = embed ? new YouTubeMedia(position, signal) : null;
  const sounds = video ? new SoundSwitch(video, player.dataset.audioSrc, signal) : null;
  const native = audio ?? sounds;
  const media = native ?? youtube;
  const ids = { entry: player.dataset.entry, session: player.dataset.session };
  const notice = player.querySelector("[data-player-notice]");
  const say = (text) => {
    if (notice) notice.textContent = text;
  };
  // Shows a guess unless a notice is there. The returned function takes it back, unless another
  // notice replaced it.
  const suggest = (text) => {
    if (!notice || notice.textContent.trim()) return () => {};
    say(text);
    return () => {
      if (notice.textContent === text) say("");
    };
  };
  // The session is no longer this player's: it ended here, or another player took it over.
  let finished = false;
  // The dock asked for its replacement already.
  let leaving = false;
  storage.write(ids);

  const post = (url, sample) =>
    fetch(url, {
      method: "POST",
      body: asForm({ ...ids, ...sample }),
      headers: { "X-CSRFToken": csrfToken() },
      credentials: "same-origin",
      keepalive: true,
    });
  const interrupt = () => {
    finished = true;
    media.pause();
    storage.write(null);
    say(player.dataset.stale);
  };
  const reporter = createReporter({
    read: () => ({ position: media.currentTime, duration: media.duration }),
    send: (sample) => post(player.dataset.progress, sample).then((response) => response.status),
    onStale: interrupt,
    onEnded: () => moveOn(),
    onTrouble: (trouble) => say(trouble ? player.dataset.trouble : ""),
    sequence,
  });

  // next and close carry the last sample, so it cannot arrive after the session ended. After a
  // takeover they carry none, and the server leaves the other player's session alone.
  const finish = (url, options = {}) => {
    if (leaving) return;
    leaving = true;
    const last = finished ? null : reporter.last(options);
    finished = true;
    media.pause();
    storage.write(null);
    dockAjax("POST", url, { ...ids, ...last });
  };
  // A mark by hand ended the session, so next carries no sample. The server answers with the
  // following entry, or an empty dock for an entry marked new.
  const moveOn = () => {
    finished = true;
    finish(player.dataset.next);
  };
  // sendBeacon cannot set headers, so the token travels in the body.
  const leave = () => {
    if (finished) return;
    const sample = reporter.beacon();
    if (sample) storage.write({ ...ids, sequence: sample.sequence, position: sample.position });
    const body = asForm({ ...ids, ...sample, csrfmiddlewaretoken: csrfToken() });
    navigator.sendBeacon?.(player.dataset.progress, body);
  };

  const on = (target, name, listener) => target.addEventListener(name, listener, { signal });
  on(media, "play", () => (player.dataset.playing = ""));
  on(media, "pause", () => {
    delete player.dataset.playing;
    reporter.save({ force: true });
  });
  on(media, "seeked", () => reporter.save({ force: true }));
  for (const name of ["timeupdate", "seeked"]) {
    on(media, name, () => markChapter(ids.entry, media.currentTime));
  }
  // Fires only while playing; the reporter saves every five seconds at most. The capsule's
  // progress line reads --played.
  on(media, "timeupdate", () => {
    reporter.save();
    const share = media.currentTime / length();
    if (Number.isFinite(share)) player.style.setProperty("--played", String(Math.min(share, 1)));
  });
  on(media, "ended", () => finish(player.dataset.next, { ended: true }));
  // A hidden tab may be closed without pagehide, and WebKit drops a fetch with keepalive on
  // pagehide; a beacon arrives in every engine.
  on(document, "visibilitychange", () => document.hidden && leave());
  on(window, "pagehide", leave);
  for (const toggle of player.querySelectorAll("[data-player-toggle]")) {
    on(toggle, "click", playOrPause);
  }
  on(player.querySelector("[data-player-close]"), "click", () => finish(player.dataset.close));
  // The element's duration once known, else the one the feed or a measurement named.
  const length = () =>
    Number.isFinite(media.duration) && media.duration > 0
      ? media.duration
      : Number(player.dataset.length) || Number.NaN;
  const face = player.querySelector("[data-audio-face]");
  if (face) bindFace(media, face, length, signal);
  // An embed has a Media Session of its own, which this page cannot reach.
  if (native) announce(native, player.dataset, length, signal);
  if (youtube) connect(embed, youtube, player.dataset, { say, suggest }, signal);
  let stopStream = () => {};
  if (video) {
    const failed = () => say(player.dataset.videoFailed);
    on(media, "error", failed);
    stopStream = stream(video, video.dataset.src, {
      // By the page's URL, so collectstatic leaves hls.js out of the bundle.
      Hls: async () => (await import(player.dataset.hls)).default,
      failed,
      start: position,
    });
    // Without controls a click plays or pauses; full screen shows the browser's own.
    on(video, "click", () => video.controls || playOrPause());
    on(document, "fullscreenchange", () => {
      video.controls = document.fullscreenElement === video;
    });
    const fullscreen = player.querySelector("[data-audio-fullscreen]");
    on(fullscreen, "click", () => toggleFullscreen(video));
    const soundOnly = player.querySelector("[data-audio-only]");
    if (soundOnly) {
      on(soundOnly, "click", () => {
        const sound = sounds.toggle();
        soundOnly.setAttribute("aria-pressed", String(sound));
        fullscreen.disabled = sound;
      });
    }
  }
  if (player.dataset.views) {
    const views = createViews({ send: postView(player.dataset.views) });
    on(media, "timeupdate", () => media.paused || views.playing(media.currentTime));
    on(media, "seeked", () => views.sought());
  }

  const play = () => media.play().catch(() => {});
  function playOrPause() {
    if (media.paused) play();
    else media.pause();
  }
  // The embed plays by its own URL, which starts at the rendered position; a newer beacon's
  // position waits as a seek until the player is ready.
  media.currentTime = position;
  if (native && !("paused" in player.dataset)) play();

  current = {
    entry: ids.entry,
    play,
    // A seek from the detail's cue or a chapter of the playing entry.
    seek(seconds) {
      media.currentTime = seconds;
      play();
    },
    // A key's command; see player_keys.mjs.
    command({ name, by, direction }) {
      if (name === "toggle") {
        playOrPause();
      } else if (name === "skip") {
        media.currentTime = skipped(media.currentTime, by, length());
      } else if (name === "chapter") {
        const starts = JSON.parse(player.dataset.chapters || "[]");
        const at = chapterTarget(starts, media.currentTime, direction);
        if (at !== null) media.currentTime = at;
      } else if (name === "mute") {
        media.muted = !media.muted;
      } else if (name === "fullscreen") {
        if (!video) embed?.requestFullscreen?.().catch(() => {});
        // Sound only shows no picture to fill the screen with.
        else if (!sounds.sound) toggleFullscreen(video);
      }
    },
    // After a change of the library: the answer replaces the player when its entry left it.
    check() {
      if (!finished) dockAjax("GET", player.dataset.check, { entry: ids.entry });
    },
    // A playback event of the account.
    follow(state) {
      if (finished) return;
      const action = follow(player.dataset, state);
      if (action === "interrupt") interrupt();
      else if (action === "next") moveOn();
    },
    // A new start replaced the dock: the old session ends with its last sample.
    unmount() {
      // Read before the abort, which drops the audio of sound only and leaves the video's place.
      const last = finished ? null : reporter.last();
      done.abort();
      media.pause();
      stopStream();
      if (!finished) post(player.dataset.close, last).catch(() => {});
    },
  };
}

export function checkPlayer() {
  current?.check();
}

export function followPlayback(state) {
  current?.follow(state);
}

export function unmountPlayer() {
  current?.unmount();
  current = null;
}

// After a reload the dock is empty; GET /player/ brings the stored player back paused.
export function rejoinPlayer(dock) {
  const stored = storage.read();
  if (!stored || dock.querySelector("#player")) return;
  const query = new URLSearchParams(fields({ entry: stored.entry, session: stored.session }));
  // A notice instead of the player must not ask again after the next reload.
  dockAjax("GET", `${dock.dataset.rejoin}?${query}`).then(() => {
    if (!dock.querySelector("#player")) storage.write(null);
  });
}

// Plays an entry: the dock's own entry resumes or moves to `position`; another starts a new
// session there, or at its saved place without one.
export function startEntry(entry, position = null) {
  if (current?.entry === String(entry)) {
    if (position === null) current.play();
    else current.seek(position);
    return;
  }
  dockAjax("POST", document.getElementById("player-dock").dataset.start, { entry, position });
}

// Names this tab's playing entry on every htmx request; Archive all spares it.
export function sendPlaying(event) {
  if (current) event.detail.ctx.request.headers["X-Playing-Entry"] = current.entry;
}

// A player key: the dock's player takes it; without one, p starts the detail's entry.
export function onPlayerKey(event) {
  const command = playerKey(event);
  if (!command) return;
  if (current) {
    event.preventDefault();
    current.command(command);
  } else if (command.name === "toggle") {
    const start = document.getElementById("start-playback");
    if (!start) return;
    event.preventDefault();
    start.click();
  }
}

// The detail's cue: a video's picture or the audio face before playback.
export function mountVideoCue(button) {
  button.addEventListener("click", () => startEntry(button.dataset.playEntry));
}

export function mountAudioCue(face) {
  bindCue(face, (position) => startEntry(face.dataset.entry, position));
}
