// SPDX-License-Identifier: AGPL-3.0-or-later
// Sends a player's position to the server. One save is in flight at a time; a newer sample
// waits and replaces an older waiting one. Each sample takes the next sequence, which the
// server requires to rise; a rejoined player starts from the stored `sequence`.

const EVERY = 5000;
const FIRST_RETRY = 2000;
const LONGEST_RETRY = 60000;
// A failed save does not stop playback; the third failure in a row shows a notice.
const TROUBLE_AFTER = 3;

export function createReporter({
  read,
  send,
  onStale,
  onEnded,
  onTrouble,
  now = Date.now,
  later = setTimeout,
  sequence: stored = 0,
}) {
  let sequence = stored;
  let lastSave = -Infinity;
  let busy = false;
  let waiting = false;
  let failures = 0;
  let closed = false;
  // Samples up to this sequence left by beacon; a conflict for an older one is no takeover.
  let beaconed = 0;

  // The sample the player reads now with the next sequence, or null before it can play.
  const sample = (ended = false) => {
    const { position, duration } = read();
    if (!Number.isFinite(position) || position < 0) return null;
    const known = Number.isFinite(duration) && duration > 0;
    return { sequence: ++sequence, position, duration: known ? duration : null, ended };
  };

  const retry = () => {
    failures += 1;
    if (failures === TROUBLE_AFTER) onTrouble(true);
    const delay = Math.min(FIRST_RETRY * 2 ** (failures - 1), LONGEST_RETRY);
    later(() => {
      waiting = true;
      flush();
    }, delay);
  };

  const answered = (sent, status) => {
    busy = false;
    if (closed) return;
    if (status === 204 || (status === 409 && sent <= beaconed)) {
      if (failures >= TROUBLE_AFTER) onTrouble(false);
      failures = 0;
      flush();
    } else if (status === 410) {
      // A mark by hand ended the session; no other player took it over.
      closed = true;
      onEnded();
    } else if (status === 409 || status === 404) {
      closed = true;
      onStale();
    } else {
      retry();
    }
  };

  // Sends the waiting sample, read when it leaves, so it carries the newest position.
  function flush() {
    if (closed || busy || !waiting) return;
    const next = sample();
    waiting = false;
    if (!next) return;
    busy = true;
    send(next).then(
      (status) => answered(next.sequence, status),
      () => answered(next.sequence, 0),
    );
  }

  return {
    save({ force = false } = {}) {
      if (closed || (!force && now() - lastSave < EVERY)) return;
      lastSave = now();
      waiting = true;
      flush();
    },
    // The final sample for next or close, which end the session; the reporter then stops.
    last({ ended = false } = {}) {
      closed = true;
      return sample(ended);
    },
    // A sample for sendBeacon, when the page may go away. Its answer never arrives.
    beacon() {
      const next = sample();
      if (next) beaconed = next.sequence;
      return next;
    },
  };
}
