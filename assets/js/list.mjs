// SPDX-License-Identifier: AGPL-3.0-or-later
// An item opened by URL may lie outside the viewport. A visible one stays where it is,
// so the list does not move under the pointer.
export function revealSelected(element, view = window) {
  const { top, bottom } = element.getBoundingClientRect();
  if (top >= 0 && bottom <= view.innerHeight) return;
  element.scrollIntoView({ block: "center" });
}
