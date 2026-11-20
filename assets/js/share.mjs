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

// A [data-share-url] button; its status line, named in aria-controls, takes the message the
// button holds in data-copied or data-failed.
export function mountShare(button) {
  button.addEventListener("click", async () => {
    const { shareUrl: url, shareTitle: title, copied, failed } = button.dataset;
    const outcome = await share({ title, url });
    const status = document.getElementById(button.getAttribute("aria-controls"));
    if (status) status.textContent = { copied, failed }[outcome] ?? "";
  });
}
