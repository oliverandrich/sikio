// SPDX-License-Identifier: AGPL-3.0-or-later
// A library list: its scroll position, its selected row and the panels of its head.
// The list scrolls in its pane from lg, and with the page below lg. Scroll anchoring is off
// for the list, so these functions alone move it.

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

// From lg the detail sits beside the list, so a page without a selection shows its first row.
// Below lg the detail replaces the list, so nothing is selected by itself. The address is
// replaced, so Back does not return to the empty detail.
export function selectFirst(list, view = window) {
  const first = list.querySelector("a[id^=play-]");
  if (!first || list.querySelector("[aria-current=true]")) return;
  if (!view.matchMedia("(width >= 64rem)").matches) return;
  // With the detail as its source, htmx names the detail as the target, and the view answers
  // with the detail alone; the row's link would push its address.
  globalThis.htmx.ajax("GET", first.href, {
    source: "#item-detail",
    target: "#item-detail",
    swap: "outerHTML",
    replace: first.href,
  });
}

// Shows or hides the panel a button controls, such as the search field or the calendar.
// A search field takes the focus when it opens; closing it empties the search, and the
// field's `search` event lists everything again.
export function mountToggle(button) {
  button.addEventListener("click", () => togglePanel(button));
  // Escape in the panel's field closes the panel, as a second click on the button does.
  const panel = document.getElementById(button.getAttribute("aria-controls"));
  panel?.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && !panel.hidden && event.target.matches?.("input")) button.click();
  });
}

export function togglePanel(
  button,
  panel = document.getElementById(button.getAttribute("aria-controls")),
) {
  const opening = panel.hidden;
  panel.hidden = !opening;
  button.setAttribute("aria-expanded", String(opening));
  const input = panel.querySelector("[type=search]");
  if (!input) return;
  if (opening) {
    input.focus();
  } else if (input.value) {
    input.value = "";
    input.dispatchEvent(new Event("search"));
  }
}
