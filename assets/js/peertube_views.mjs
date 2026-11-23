// SPDX-License-Identifier: AGPL-3.0-or-later
// Reports views of a PeerTube video to its instance, as the instance's own player does.
// PeerTube expects a report every 5 to 10 seconds of playback. The instance counts a view per
// `sessionId`, unless it counts by address.

export const INTERVAL = 10_000;

// `playing` reports the position at most every INTERVAL; after `sought`, the next report says so.
export function createViews({ send, now = Date.now, session = globalThis.crypto.randomUUID() }) {
  let last = -Infinity;
  let seek = false;
  return {
    playing(position) {
      if (now() - last < INTERVAL) return;
      last = now();
      send({ currentTime: Math.floor(position), sessionId: session, ...(seek && { viewEvent: "seek" }) });
      seek = false;
    },
    sought() {
      seek = true;
    },
  };
}

// Sends a report to `url` without credentials or referrer. A failed report is dropped.
export function postView(url, fetch = globalThis.fetch) {
  return (body) =>
    fetch(url, {
      method: "POST",
      credentials: "omit",
      referrerPolicy: "no-referrer",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }).catch(() => {});
}
