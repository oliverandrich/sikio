// SPDX-License-Identifier: AGPL-3.0-or-later
// Shares an item's original page through the system's share sheet; without one, or when the
// browser refuses it, the address goes to the clipboard.

// Closing the sheet throws AbortError, and a click on an open sheet InvalidStateError.
const SETTLED = new Set(["AbortError", "InvalidStateError"]);

// Answers "shared", "copied" or "failed".
export async function share(link, navigator = globalThis.navigator) {
  if (navigator?.share) {
    try {
      await navigator.share(link);
      return "shared";
    } catch (error) {
      if (SETTLED.has(error?.name)) return "shared";
      if (error?.name !== "NotAllowedError") return "failed";
    }
  }
  // Outside a secure context there is no clipboard, and the write throws.
  try {
    await navigator.clipboard.writeText(link.url);
    return "copied";
  } catch {
    return "failed";
  }
}

// How long the button shows a copy's outcome.
export const CONFIRM_MS = 2000;

const timers = new WeakMap();

// A [data-share-url] button. Without a share sheet it names copying through data-mode and
// data-copy-label. A copy's outcome shows in data-outcome; its status line, named in
// aria-controls, takes the message from data-copied or data-failed for screen readers.
export function mountShare(button, navigator = globalThis.navigator) {
  if (!navigator?.share) {
    button.dataset.mode = "copy";
    button.setAttribute("aria-label", button.dataset.copyLabel);
    button.setAttribute("title", button.dataset.copyLabel);
  }
  button.addEventListener("click", async () => {
    const { shareUrl: url, shareTitle: title } = button.dataset;
    const outcome = await share({ title, url }, navigator);
    if (outcome === "shared") return;
    const status = document.getElementById(button.getAttribute("aria-controls"));
    if (status) status.textContent = button.dataset[outcome];
    button.dataset.outcome = outcome;
    clearTimeout(timers.get(button));
    timers.set(button, setTimeout(() => delete button.dataset.outcome, CONFIRM_MS));
  });
}
