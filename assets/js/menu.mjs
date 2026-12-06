// SPDX-License-Identifier: AGPL-3.0-or-later
// A <details> menu closes on a click outside, on Escape and on a choice inside it.
// A <details> element closes only when its own summary is pressed. A choice marked
// data-menu-stay keeps the menu open, so the menu can show its outcome, such as a copied link.

const listening = new WeakMap(); // menu → its AbortController

export function mountMenu(menu, doc = globalThis.document) {
  const done = new AbortController();
  listening.set(menu, done);
  const { signal } = done;
  const close = () => menu.removeAttribute("open");
  doc.addEventListener(
    "click",
    (event) => {
      if (menu.open && !menu.contains(event.target)) close();
    },
    { signal },
  );
  doc.addEventListener(
    "keydown",
    (event) => {
      if (event.key !== "Escape" || !menu.open) return;
      close();
      menu.querySelector("summary")?.focus();
    },
    { signal },
  );
  menu.addEventListener(
    "click",
    (event) => {
      if (event.target.closest("a:not([data-menu-stay]), button:not([data-menu-stay])")) close();
    },
    { signal },
  );
}

export function unmountMenu(menu) {
  listening.get(menu)?.abort();
}
