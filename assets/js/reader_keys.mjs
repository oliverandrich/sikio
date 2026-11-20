// SPDX-License-Identifier: AGPL-3.0-or-later
// Keys of the library: j and k move the selection, m toggles its mark, s its star, f opens the
// search and ? the overview of the keys. They press the page's own links and buttons, so a key
// does what a click does.

const TOGGLES = new Set(["m", "s", "f", "?"]);
const FIELDS = new Set(["INPUT", "TEXTAREA", "SELECT"]);
// The button each toggle key presses.
const BUTTONS = { s: "favourite", "?": "show-shortcuts" };

// The library key of a keydown, or null. Keys with a modifier, in a form control or in an open
// dialog belong elsewhere. A held key repeats a move but not a toggle.
export function readerKey(event) {
  const target = event.target;
  if (event.metaKey || event.ctrlKey || event.altKey) return null;
  if (target?.isContentEditable || FIELDS.has(target?.tagName)) return null;
  if (target?.closest?.("dialog[open]")) return null;
  if (TOGGLES.has(event.key)) return event.repeat ? null : event.key;
  return event.key === "j" || event.key === "k" ? event.key : null;
}

// The row link that j or k selects after `current`; without a selection, j takes the first.
export function neighbour(links, current, key) {
  if (!current) return key === "j" ? (links[0] ?? null) : null;
  return links[links.indexOf(current) + (key === "j" ? 1 : -1)] ?? null;
}

// The button m presses: a finished item goes back to the new ones, any other is finished.
export function markButton(detail) {
  return detail.querySelector("#mark-new") ?? detail.querySelector("#mark-completed");
}

// A keydown anywhere on a page; only a library page has keys.
export function onReaderKey(event) {
  if (!document.getElementById("library")) return;
  const key = readerKey(event);
  if (key === "j" || key === "k") {
    const links = [...document.querySelectorAll("#list a[id^=play-]")];
    const current = document.querySelector("#list a[aria-current=true]");
    const next = neighbour(links, current, key);
    if (next) {
      next.click();
      next.scrollIntoView({ block: "nearest" });
    } else if (key === "j") {
      // The sentinel below the last row loads the next batch when it comes into view.
      document.getElementById("rows-later")?.scrollIntoView({ block: "nearest" });
    }
  } else if (key === "m") {
    const detail = document.getElementById("item-detail");
    if (detail) markButton(detail)?.click();
  } else if (key === "f") {
    // Otherwise the f is typed into the field once it has the focus.
    event.preventDefault();
    if (document.getElementById("search-form")?.hidden) {
      document.getElementById("toggle-search")?.click();
    } else {
      document.getElementById("search-input")?.focus();
    }
  } else if (key) {
    document.getElementById(BUTTONS[key])?.click();
  }
}
