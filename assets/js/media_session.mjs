// SPDX-License-Identifier: AGPL-3.0-or-later
// The Media Session for the dock's audio: lock screen, control centre, headphone and media
// keys. Skips use the action's `seekOffset`, which iOS shows on its buttons, else 15 and 30
// seconds like the dock's buttons.
import { AHEAD, BACK, skipped } from "./audio_face.mjs";

// The handlers for an audio element, by Media Session action.
export function actions(audio, length) {
  const skip = (by) => {
    audio.currentTime = skipped(audio.currentTime, by, length());
  };
  return {
    play: () => audio.play().catch(() => {}),
    pause: () => audio.pause(),
    seekbackward: ({ seekOffset }) => skip(seekOffset > 0 ? -seekOffset : BACK),
    seekforward: ({ seekOffset }) => skip(seekOffset > 0 ? seekOffset : AHEAD),
    seekto: ({ seekTime }) => {
      audio.currentTime = seekTime;
    },
  };
}

// Announces the audio with its title, source and artwork until `signal` aborts. A browser may
// refuse single actions, which the others survive.
export function announce(audio, { title, source, artwork }, length, signal, browser = globalThis) {
  const session = browser.navigator?.mediaSession;
  if (!session || typeof browser.MediaMetadata !== "function") return;
  const handlers = actions(audio, length);
  const handle = (action, handler) => {
    try {
      session.setActionHandler(action, handler);
    } catch {
      // An action this browser does not know.
    }
  };
  session.metadata = new browser.MediaMetadata({
    title,
    artist: source,
    artwork: artwork ? [{ src: new URL(artwork, browser.location.href).href }] : [],
  });
  for (const [action, handler] of Object.entries(handlers)) handle(action, handler);
  // The position state needs a finite duration; a stream may name none but the feed's.
  const place = () => {
    const duration = length();
    if (!session.setPositionState || !Number.isFinite(duration)) return;
    session.setPositionState({
      duration,
      position: Math.min(audio.currentTime, duration),
      playbackRate: audio.playbackRate,
    });
  };
  for (const name of ["durationchange", "seeked", "ratechange", "play", "pause"]) {
    audio.addEventListener(name, place, { signal });
  }
  signal.addEventListener("abort", () => {
    for (const action of Object.keys(handlers)) handle(action, null);
    session.metadata = null;
  });
}
