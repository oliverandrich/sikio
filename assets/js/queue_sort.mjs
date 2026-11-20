// SPDX-License-Identifier: AGPL-3.0-or-later
// Reorders queue rows by their [data-move] handles, with the pointer or the arrow keys.
// During a drag the row follows the pointer and the other rows shift by CSS transforms.
// The page moves the row at once and posts its new index to the item's URL, which holds the
// queue's order. After a failed post the page loads again through its boosted swap, so the
// player beside it keeps playing, and shows the order the server kept.

// Drop index: the number of other rows whose vertical middle is above the pointer.
export function dropIndex(middles, y) {
  return middles.filter((middle) => middle < y).length;
}

// Shift of each of the other `count` rows for a move from `from` to `to`, top to bottom:
// -1 one place up, 1 one place down, 0 unchanged.
export function shifts(from, to, count) {
  return Array.from({ length: count }, (_, k) =>
    from <= k && k < to ? -1 : to <= k && k < from ? 1 : 0,
  );
}

// Target index for ArrowUp or ArrowDown on the row at `index` of `count`, or null.
export function keyIndex(key, index, count) {
  if (key === "ArrowUp" && index > 0) return index - 1;
  if (key === "ArrowDown" && index < count - 1) return index + 1;
  return null;
}

// Puts `row` at `index` among the `others`, the queue's rows without it.
export function place(row, others, index) {
  if (index < others.length) others[index].before(row);
  else others.at(-1)?.after(row);
}

const reloadPage = () =>
  globalThis.htmx.ajax("GET", window.location.href, {
    target: "#page-content",
    select: "#page-content",
    swap: "outerHTML",
  });

export function mountQueue(list, { reload = reloadPage } = {}) {
  const rows = () => [...list.querySelectorAll("article")];
  let drag = null;

  // Puts the handle's row at `index` among the `others` and posts the move.
  const move = (handle, row, others, index) => {
    place(row, others, index);
    globalThis.htmx.ajax("POST", handle.dataset.move, {
      source: handle,
      swap: "none",
      values: { action: "move", index },
    });
  };
  // htmx dispatches these on the handle: a refused move, or no answer.
  for (const name of ["htmx:response:error", "htmx:error"]) {
    list.addEventListener(name, (event) => {
      if (event.target.closest?.("[data-move]")) reload();
    });
  }

  list.addEventListener("pointerdown", (event) => {
    const handle = event.target.closest?.("[data-move]");
    if (!handle || event.button > 0) return;
    event.preventDefault();
    const row = handle.closest("article");
    const all = rows();
    const others = all.filter((other) => other !== row);
    // Measured once before any transform, so shifted rows do not change the drop targets.
    const middles = others.map((other) => {
      const box = other.getBoundingClientRect();
      return box.top + box.height / 2;
    });
    drag = {
      handle,
      row,
      others,
      middles,
      from: all.indexOf(row),
      to: all.indexOf(row),
      height: row.getBoundingClientRect().height,
      startY: event.clientY,
    };
    handle.setPointerCapture?.(event.pointerId);
    Object.assign(row.style, { position: "relative", zIndex: "1", background: "var(--color-surface)" });
    for (const other of others) other.style.transition = "transform 150ms ease";
  });

  list.addEventListener("pointermove", (event) => {
    if (!drag) return;
    drag.row.style.transform = `translateY(${event.clientY - drag.startY}px)`;
    const to = dropIndex(drag.middles, event.clientY);
    if (to === drag.to) return;
    drag.to = to;
    shifts(drag.from, to, drag.others.length).forEach((shift, k) => {
      drag.others[k].style.transform = shift ? `translateY(${shift * drag.height}px)` : "";
    });
  });

  const drop = (event) => {
    if (!drag) return;
    const { handle, row, others, middles, from } = drag;
    drag = null;
    for (const moved of [row, ...others]) {
      Object.assign(moved.style, { transform: "", position: "", zIndex: "", background: "", transition: "" });
    }
    const to = dropIndex(middles, event.clientY);
    if (to !== from) move(handle, row, others, to);
  };
  list.addEventListener("pointerup", drop);
  list.addEventListener("pointercancel", drop);

  list.addEventListener("keydown", (event) => {
    const handle = event.target.closest?.("[data-move]");
    if (!handle) return;
    const row = handle.closest("article");
    const all = rows();
    const index = keyIndex(event.key, all.indexOf(row), all.length);
    if (index === null) return;
    event.preventDefault();
    move(
      handle,
      row,
      all.filter((other) => other !== row),
      index,
    );
    // Moving the row in the document takes the focus from its handle.
    handle.focus();
  });
}
