// SPDX-License-Identifier: AGPL-3.0-or-later
// Below lg the row of round buttons gets a backing once the page scrolls, and the page's heading
// moves into it once it scrolled under them, as on iOS. app.css hides #top-title at the top.

// A list's heading has no box while its row's detail replaces the list. A page whose heading
// the row should never show marks it data-top-title="off", such as the home's hidden one.
function heading() {
  return [...document.querySelectorAll('#member-content h1:not([data-top-title="off"])')].find(
    (h) => h.offsetParent !== null,
  );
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
  const text = shown && shown.getBoundingClientRect().bottom <= edge ? shown.textContent.trim() : "";
  // A new text node on every frame would lay the row out again while scrolling.
  if (title.textContent !== text) title.textContent = text;
}

let frame = 0;

// Places the title in the next frame; app.js calls it on scroll, resize and after every swap.
export function scheduleTopTitle() {
  frame ||= requestAnimationFrame(() => {
    frame = 0;
    placeTopTitle();
  });
}
