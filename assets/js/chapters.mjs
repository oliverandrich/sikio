// SPDX-License-Identifier: AGPL-3.0-or-later
// The chapter list in the detail. A chapter plays its entry from its start, and while the dock
// plays that entry the list marks the chapter at the position.
import { currentChapter } from "./audio_face.mjs";

// Marks the chapter at `position` in the detail's list of `entry`, if the detail shows it.
// timeupdate fires several times a second; a row changes only when its chapter does.
export function markChapter(entry, position) {
  const list = document.querySelector(`#item-chapters[data-entry="${entry}"]`);
  if (!list) return;
  const rows = [...list.querySelectorAll("[data-chapter-at]")];
  const index = currentChapter(
    rows.map((row) => Number(row.dataset.chapterAt)),
    position,
  );
  rows.forEach((row, at) => {
    const now = at === index;
    if (now === row.hasAttribute("aria-current")) return;
    // aria-current="" would read as false, so the attribute goes with a value or not at all.
    if (now) row.setAttribute("aria-current", "true");
    else row.removeAttribute("aria-current");
  });
}

// A click on a chapter plays the entry from the chapter's start.
export function mountChapters(list, start) {
  list.addEventListener("click", (event) => {
    const row = event.target.closest("[data-chapter-at]");
    if (row) start(list.dataset.entry, Number(row.dataset.chapterAt));
  });
}
