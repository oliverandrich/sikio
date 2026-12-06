// SPDX-License-Identifier: AGPL-3.0-or-later
// Below lg the row of round buttons gets a backing once the page scrolls, and the page's heading
// moves into it once it scrolled under them, as on iOS. app.css hides #top-title at the top.

// The row shows a page's h1, or an element marked data-top-title, such as an item's head.
// A value of data-top-title replaces the element's text; "off" marks one the row never shows.
// data-top-icon names an image to show in front of the text.
// A list's heading has no box while its row's detail replaces the list.
const HEADINGS = '#member-content :is(h1, [data-top-title]):not([data-top-title="off"])';

function heading() {
  return [...document.querySelectorAll(HEADINGS)].find((h) => h.offsetParent !== null);
}

export function placeTopTitle() {
  const title = document.getElementById("top-title");
  // From lg #top-title has no box.
  const edge = title?.offsetHeight ?? 0;
  if (!edge) return;
  // Content scrolls under the row from the first pixel, such as a detail's notes above its cue.
  title.toggleAttribute("data-shown", scrollY > 0);
  // The heading counts as gone once its bottom passed the row's bottom edge.
  const shown = heading();
  const gone = Boolean(shown) && shown.getBoundingClientRect().bottom <= edge;
  const text = gone ? (shown.dataset.topTitle || shown.textContent).trim() : "";
  const icon = gone ? (shown.dataset.topIcon ?? "") : "";
  // New nodes on every frame would lay the row out again while scrolling.
  const key = `${icon}\n${text}`;
  if (title.dataset.key === key) return;
  title.dataset.key = key;
  const image = icon ? Object.assign(document.createElement("img"), { src: icon, alt: "" }) : "";
  title.replaceChildren(image, text);
}

let frame = 0;

// Places the title in the next frame; app.js calls it on scroll, resize and after every swap.
export function scheduleTopTitle() {
  frame ||= requestAnimationFrame(() => {
    frame = 0;
    placeTopTitle();
  });
}
