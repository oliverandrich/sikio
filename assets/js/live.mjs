// SPDX-License-Identifier: AGPL-3.0-or-later
// The account's server-sent events in #live, which base.html opens beside the dock. hx-sse
// dispatches each named event on the stream element with its JSON in event.detail.data.

// Passes each event named in `handlers` to its handler as parsed JSON.
export function listen(stream, handlers) {
  for (const [name, handle] of Object.entries(handlers)) {
    stream.addEventListener(name, (event) => handle(JSON.parse(event.detail.data)));
  }
}

// Coalesces changes as Sikio's Elixir version did: the first reloads at once and opens a
// window of `wait` ms; changes within it reload once when it closes. While `blocked()`, a change
// waits for `freed()`.
export function createReloader({ reload, blocked = () => false, later = setTimeout, wait = 1000 }) {
  let open = false;
  let pending = false;
  const run = () => {
    if (blocked()) {
      pending = true;
      return;
    }
    pending = false;
    open = true;
    reload();
    later(() => {
      open = false;
      if (pending) run();
    }, wait);
  };
  return {
    changed() {
      if (open) pending = true;
      else run();
    },
    freed() {
      if (pending && !open) run();
    },
  };
}

// A page marked data-live-reload, such as a library page or the subscriptions, loads again in
// place; morphing keeps the scroll position, the focus and unchanged elements. The header tells
// the library to answer an item that left with its list.
export function reloadPage() {
  if (!document.querySelector("[data-live-reload]")) return;
  globalThis.htmx.ajax("GET", window.location.href, {
    target: "#page-content",
    select: "#page-content",
    swap: "outerMorph",
    headers: { "X-Live-Reload": "true" },
  });
}

// A reload would replace an open dialog's form, and the value of a field one types into.
export function busy() {
  const focused = document.activeElement;
  return (
    document.querySelector("dialog[open]") !== null ||
    Boolean(focused?.matches?.("#page-content :is(input, textarea, select)"))
  );
}

// A dialog can open while a reload is under way; its answer would replace the dialog too.
export function comesTooLate(ctx, blocked = busy) {
  return ctx.request.headers["X-Live-Reload"] === "true" && blocked();
}

// This tab's id; see sikio.live.TabMiddleware.
export const TAB = globalThis.crypto?.randomUUID?.() ?? `${Date.now()}-${Math.random()}`;

// Names this tab on htmx requests from the page, whose answers update the page themselves.
// The dock's requests update only the dock, so their changes reload the page.
export function sendTab(event) {
  const { ctx } = event.detail;
  if (ctx.sourceElement?.closest?.("#page-content")) ctx.request.headers["X-Tab"] = TAB;
}

// Runs `handle` for a change another tab or another device caused.
export function fromOtherTab(handle) {
  return (value) => {
    if (value.tab !== TAB) handle();
  };
}
