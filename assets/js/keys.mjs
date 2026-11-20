// SPDX-License-Identifier: AGPL-3.0-or-later
// What every key map of the page shares.

const FIELDS = new Set(["INPUT", "TEXTAREA", "SELECT"]);

// Whether a keydown belongs elsewhere: with a modifier, in a form control or in an open dialog.
// Every page shortcut checks this first.
export function elsewhere(event) {
  const target = event.target;
  if (event.metaKey || event.ctrlKey || event.altKey) return true;
  if (target?.isContentEditable || FIELDS.has(target?.tagName)) return true;
  return Boolean(target?.closest?.("dialog[open]"));
}
