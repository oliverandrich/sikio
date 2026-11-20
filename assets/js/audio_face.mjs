// SPDX-License-Identifier: AGPL-3.0-or-later
// The dock's controls for an audio element: play, seek bar, times, skips and speed.
// The server renders the markup and its labels; this module maps input to the element and
// writes the element's state back.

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

const write = (element, text) => {
  if (element && element.textContent !== text) element.textContent = text;
};

// Binds the face to the audio element until `signal` aborts.
export function bindFace(audio, face, length, signal) {
  const part = (name) => face.querySelector(`[data-audio-${name}]`);
  const seek = part("seek");
  const speed = part("speed");
  const locale = document.documentElement.lang || undefined;
  const listen = (target, name, callback) => target.addEventListener(name, callback, { signal });
  let dragging = false;

  const show = (position) => {
    write(part("elapsed"), clock(position));
    write(part("left"), left(position, length()));
    seek.setAttribute("aria-valuetext", where(face.dataset.positionOf, position, length()));
  };
  const follow = () => {
    if (dragging) return;
    const duration = length();
    if (Number.isFinite(duration) && duration > 0) seek.max = String(Math.floor(duration));
    seek.value = String(Math.floor(audio.currentTime));
    show(audio.currentTime);
  };
  const setSpeed = (rate) => {
    audio.playbackRate = rate;
    // A new source resets the rate to its default, so the default carries it too.
    audio.defaultPlaybackRate = rate;
    write(speed, speedLabel(rate, locale));
  };

  for (const name of ["timeupdate", "loadedmetadata", "durationchange", "seeked"]) {
    listen(audio, name, follow);
  }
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
  listen(speed, "click", () => {
    const rate = nextSpeed(audio.playbackRate);
    speeds.write(rate);
    setSpeed(rate);
  });
  setSpeed(speeds.read());
}
