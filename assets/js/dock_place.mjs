// SPDX-License-Identifier: AGPL-3.0-or-later
// Chooses where #player shows. The player never moves in the DOM: a moved YouTube iframe would
// load again. This module sets `data-place` for app.css and reserves room for the player.
//
// - pinned: over #player-slot, when the detail shows the playing entry. It sticks to the detail
//   column's top from lg, and below the row of round buttons on a phone.
// - compact: from lg in every other case, a window at the bottom left over sidebar and list.
//   Playback is global and the selection is not, so the detail column stays free.
// - floating: below lg in every other case, the capsule at the bottom.

const WIDE = "(width >= 64rem)";

export function placement({ wide, shown, playing }) {
  if (shown && shown === playing) return "pinned";
  return wide ? "compact" : "floating";
}

// The bottom root margin that moves the root's bottom edge up to the sticking edge. From lg the
// root is the detail column, and the edge its top; on a phone the root is the viewport, and the
// edge lies the height of #top-bar, the row of round buttons, below its top.
export function stickMargin({ wide, bar, viewport, column }) {
  return wide ? -column : bar - viewport;
}

// The pinned player sticks once its slot's top has passed the sticking edge. The root margin
// reaches far up and ends at that edge, so the slot intersects exactly while its top lies above.
// A new player on the same slot needs a new observer too: an observer reports only changes.
let stuck = { key: null, observer: null };

function stick(player, slot, root, below) {
  const key = [player, slot, root, below];
  if (stuck.key?.every((part, index) => part === key[index])) return;
  stuck.observer?.disconnect();
  const observer = new IntersectionObserver(
    // One callback may deliver several entries, oldest first; the last is the current state.
    (entries) => player.toggleAttribute("data-stuck", entries.at(-1).isIntersecting),
    { root, rootMargin: `100000px 0px ${below}px 0px` },
  );
  observer.observe(slot);
  stuck = { key, observer };
}

function unstick(player) {
  stuck.observer?.disconnect();
  stuck = { key: null, observer: null };
  player?.removeAttribute("data-stuck");
}

function place() {
  const wide = window.matchMedia(WIDE).matches;
  const player = document.getElementById("player");
  const detail = document.getElementById("item-detail");
  const slot = detail?.querySelector("#player-slot") ?? null;
  if (!player) {
    unstick(null);
    slot?.removeAttribute("data-pinned");
    slot?.style.removeProperty("height");
    return;
  }
  const shown = detail && detail.offsetParent !== null ? detail.dataset.entryId : null;
  const where = placement({ wide, shown, playing: player.dataset.entry });
  const pinned = Boolean(slot && where === "pinned");
  player.dataset.place = where;
  // An inline width, not anchor-size(): Safari evaluated the player's container queries before
  // an anchor-sized width resolved, and the controls jumped as the time text changed.
  player.style.width = pinned ? `${slot.clientWidth}px` : "";
  // A stuck video is smaller; the slot keeps the full height, so the notes do not move.
  const room = player.hasAttribute("data-stuck") && slot ? slot.offsetHeight : player.offsetHeight;
  // app.css pads sidebar and list by this height below the compact window; they are no
  // descendants of the dock, so the property sits on the root.
  document.documentElement.style.setProperty("--player-height", `${room}px`);
  if (pinned) {
    const bar = document.getElementById("top-bar")?.offsetHeight ?? 0;
    const below = stickMargin({ wide, bar, viewport: innerHeight, column: detail.clientHeight });
    stick(player, slot, wide ? detail : null, below);
  } else {
    unstick(player);
  }
  if (slot) {
    slot.style.height = pinned ? `${room}px` : "";
    slot.toggleAttribute("data-pinned", pinned);
  }
}

let frame = 0;

// Places the player in the next frame; app.js calls it after every swap and resize.
export function schedulePlacement() {
  frame ||= requestAnimationFrame(() => {
    frame = 0;
    place();
  });
}

// A loading video or an opened capsule changes the player's size without a swap. The observer
// runs after layout and before paint, so no stale frame shows.
const sizes = typeof ResizeObserver === "function" ? new ResizeObserver(() => {
  cancelAnimationFrame(frame);
  frame = 0;
  place();
}) : null;

export const watchPlayer = (player) => sizes?.observe(player);
export const unwatchPlayer = (player) => sizes?.unobserve(player);
