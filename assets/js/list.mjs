// SPDX-License-Identifier: AGPL-3.0-or-later
// The scroll position of a library list. It scrolls in its pane from lg, and with the page
// below lg. Scroll anchoring is off for the list, so these functions alone move it.

// On load, an item opened by URL may lie outside the viewport; a visible one stays where it is.
// The server holds back the sentinel above that item: shown before the scroll, it would load
// the batch above at once. Rows loaded above the first one later keep it in place.
export function openList(list, view = window) {
  const selected = list.querySelector("[aria-current=true]");
  if (selected) {
    const { top, bottom } = selected.getBoundingClientRect();
    if (top < 0 || bottom > view.innerHeight) selected.scrollIntoView({ block: "center" });
  }
  list.querySelector("#rows-earlier[hidden]")?.removeAttribute("hidden");
  holdPosition(list, view);
}

function holdPosition(list, view) {
  let row = null;
  let before = 0;
  list.addEventListener("htmx:before:swap", (event) => {
    if (event.target.id !== "rows-earlier") return;
    row = event.target.nextElementSibling;
    before = row?.getBoundingClientRect().top ?? 0;
  });
  list.addEventListener("htmx:after:swap", () => {
    if (!row) return;
    const shift = row.getBoundingClientRect().top - before;
    row = null;
    if (shift) scroller(list, view).scrollBy(0, shift);
  });
}

function scroller(list, view) {
  const pane = list.closest("#list-scroll");
  return pane && view.getComputedStyle(pane).overflowY === "auto" ? pane : view;
}

// A row loads its detail in place, so the list marks that row as the current one.
export function markSelected(detail, list = document.querySelector("#list")) {
  if (!list) return;
  for (const current of list.querySelectorAll("[aria-current=true]")) {
    current.removeAttribute("aria-current");
  }
  list.querySelector(`#play-${detail.dataset.entryId}`)?.setAttribute("aria-current", "true");
}
