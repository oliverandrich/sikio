// SPDX-License-Identifier: AGPL-3.0-or-later
// The audio face: seek bar with chapter marks, times, the current chapter, skips and speed.
// The server renders the markup and its labels, in the dock and as the detail's cue. This module
// maps input to the dock's media and writes the media's state back; audio_cue.mjs reuses its
// helpers for the cue.

const SPEEDS = [0.75, 1, 1.25, 1.5, 1.75, 2];
const SPEED_KEY = "sikio:speed";

// m:ss, or h:mm:ss from one hour.
export function clock(seconds) {
  const total = Number.isFinite(seconds) && seconds > 0 ? Math.floor(seconds) : 0;
  const [h, m, s] = [Math.floor(total / 3600), Math.floor(total / 60) % 60, total % 60];
  const pad = (n) => String(n).padStart(2, "0");
  return h > 0 ? `${h}:${pad(m)}:${pad(s)}` : `${m}:${pad(s)}`;
}

// The time left with a U+2212 minus sign; empty while the duration is unknown.
export function left(position, duration) {
  if (!Number.isFinite(duration) || duration <= 0) return "";
  return `−${clock(Math.max(duration - position, 0))}`;
}

// The skip buttons' amounts, which the keys and the Media Session use as well.
export const BACK = -15;
export const AHEAD = 30;

export function skipped(position, by, duration) {
  const target = Math.max(position + by, 0);
  return Number.isFinite(duration) && duration > 0 ? Math.min(target, duration) : target;
}

// The next speed above `rate`; after the fastest the slowest.
export function nextSpeed(rate) {
  return SPEEDS.find((speed) => speed > rate + 0.001) ?? SPEEDS[0];
}

export function speedLabel(rate, locale) {
  return `${new Intl.NumberFormat(locale, { maximumFractionDigits: 2 }).format(rate)}×`;
}

// The seek bar's spoken value, from a template such as "{position} of {duration}".
export function where(template, position, duration) {
  return template.replace("{position}", clock(position)).replace("{duration}", clock(duration));
}

// The speed this browser chose last; localStorage may be missing or refuse access.
const speeds = {
  read() {
    try {
      return Number(globalThis.localStorage?.getItem(SPEED_KEY)) || 1;
    } catch {
      return 1;
    }
  },
  write(rate) {
    try {
      globalThis.localStorage?.setItem(SPEED_KEY, String(rate));
    } catch {
      // The next player starts at 1× then.
    }
  },
};

// timeupdate fires several times a second, but the shown time changes once a second.
const write = (element, text) => {
  if (element && element.textContent !== text) element.textContent = text;
};

export const part = (face, name) => face.querySelector(`[data-audio-${name}]`);
const marks = (face) => [...face.querySelectorAll("[data-audio-mark]")];

// The index of the last chapter begun at `position`; -1 before the first.
export function currentChapter(starts, position) {
  return starts.findLastIndex((start) => start <= position);
}

// The title of the chapter at `position`; empty before the first or without chapters.
export function chapterAt(face, position) {
  const listed = marks(face);
  const index = currentChapter(
    listed.map((mark) => Number(mark.dataset.at)),
    position,
  );
  return listed[index]?.dataset.title ?? "";
}

// Places the marks for `duration`; a mark at 0 or at or past the end is hidden.
export function placeMarks(face, duration) {
  if (!(duration > 0)) return;
  for (const mark of marks(face)) {
    const at = Number(mark.dataset.at);
    mark.style.setProperty("--at", String(at / duration));
    mark.hidden = !(at > 0 && at < duration);
  }
}

// Shows a position: times, the chapter label, played marks, the spoken value and --share.
export function paint(face, position, duration) {
  const chapter = chapterAt(face, position);
  write(part(face, "elapsed"), clock(position));
  // While the pointer hovers the bar, the label keeps the hovered chapter; see namesHovered.
  const label = part(face, "chapter");
  if (label && !("hovered" in label.dataset)) write(label, chapter);
  write(part(face, "left"), left(position, duration));
  for (const mark of marks(face)) {
    const played = Number(mark.dataset.at) <= position;
    if (played !== "played" in mark.dataset) {
      if (played) mark.dataset.played = "";
      else delete mark.dataset.played;
    }
  }
  const spoken = where(face.dataset.positionOf, position, duration);
  part(face, "seek").setAttribute("aria-valuetext", chapter ? `${spoken}, ${chapter}` : spoken);
  const share = duration > 0 ? Math.min(position / duration, 1) : 0;
  part(face, "bar").style.setProperty("--share", String(share));
}

// While the pointer hovers the seek bar, the label names the chapter under it. The thumb's
// centre ranges from 6px to the width minus 6px; the pointer's offset maps to that range.
export function namesHovered(face, listen) {
  const seek = part(face, "seek");
  const label = part(face, "chapter");
  if (!label) return;
  listen(seek, "pointermove", (event) => {
    label.dataset.hovered = "";
    const share = (event.offsetX - 6) / Math.max(seek.clientWidth - 12, 1);
    label.textContent = chapterAt(face, Math.min(Math.max(share, 0), 1) * Number(seek.max));
  });
  listen(seek, "pointerleave", () => {
    delete label.dataset.hovered;
    label.textContent = chapterAt(face, Number(seek.value));
  });
}

// Binds the face to the audio element until `signal` aborts.
export function bindFace(audio, face, length, signal) {
  const seek = part(face, "seek");
  const speed = part(face, "speed");
  const locale = document.documentElement.lang || undefined;
  const listen = (target, name, callback) => target.addEventListener(name, callback, { signal });
  let dragging = false;

  const show = (position) => paint(face, position, length());
  const follow = () => {
    if (dragging) return;
    seek.value = String(Math.floor(audio.currentTime));
    show(audio.currentTime);
  };
  // The bar's end and the marks change only with the duration.
  const measure = () => {
    const duration = length();
    if (Number.isFinite(duration) && duration > 0) seek.max = String(Math.floor(duration));
    placeMarks(face, duration);
    follow();
  };
  const setSpeed = (rate) => {
    audio.playbackRate = rate;
    // A new source resets the rate to its default, so the default carries it too.
    audio.defaultPlaybackRate = rate;
    write(speed, speedLabel(rate, locale));
  };

  for (const name of ["timeupdate", "seeked"]) listen(audio, name, follow);
  for (const name of ["loadedmetadata", "durationchange"]) listen(audio, name, measure);
  // `input` moves the display while dragging; `change`, on release or a key, seeks.
  listen(seek, "input", () => {
    dragging = true;
    show(Number(seek.value));
  });
  // Dragging back to the start value fires no `change`, so these end the drag as well.
  for (const name of ["pointerup", "keyup", "blur"]) listen(seek, name, () => (dragging = false));
  listen(seek, "change", () => {
    dragging = false;
    audio.currentTime = Number(seek.value);
    follow();
  });
  for (const button of face.querySelectorAll("[data-audio-skip]")) {
    listen(button, "click", () => {
      audio.currentTime = skipped(audio.currentTime, Number(button.dataset.audioSkip), length());
      follow();
    });
  }
  namesHovered(face, listen);
  listen(speed, "click", () => {
    const rate = nextSpeed(audio.playbackRate);
    speeds.write(rate);
    setSpeed(rate);
  });
  setSpeed(speeds.read());
}
