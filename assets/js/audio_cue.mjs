// SPDX-License-Identifier: AGPL-3.0-or-later
// The detail's audio face before playback. It loads no media; play, a seek or a skip starts the
// dock's player at the chosen place, which then lies over the cue; see dock_place.mjs. `start`
// takes null for the saved place.
import { namesHovered, paint, part, skipped } from "./audio_face.mjs";

export function bindCue(face, start) {
  const seek = part(face, "seek");
  const length = () => Number(face.dataset.length) || Number.NaN;
  const value = () => Number(seek.value);
  const listen = (target, name, callback) => target.addEventListener(name, callback);
  listen(part(face, "play"), "click", () => start(null));
  listen(seek, "input", () => paint(face, value(), length()));
  listen(seek, "change", () => start(value()));
  for (const button of face.querySelectorAll("[data-audio-skip]")) {
    const by = Number(button.dataset.audioSkip);
    listen(button, "click", () => start(skipped(value(), by, length())));
  }
  namesHovered(face, listen);
}
