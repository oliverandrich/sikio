// SPDX-License-Identifier: AGPL-3.0-or-later
import assert from "node:assert/strict";
import { test } from "node:test";

import { TAB, comesTooLate, createReloader, fromOtherTab, listen, sendTab } from "./live.mjs";

test("each named event reaches its handler with its parsed JSON", () => {
  const stream = new EventTarget();
  const received = [];
  listen(stream, { playback: (value) => received.push(value) });
  const event = new Event("playback");
  event.detail = { data: '{"entry":7}' };
  stream.dispatchEvent(event);
  stream.dispatchEvent(new Event("other"));
  assert.deepEqual(received, [{ entry: 7 }]);
});

// A reloader whose window closes when the test runs `close()`.
const setup = ({ blocked = false } = {}) => {
  const state = { reloads: 0, blocked, timers: [] };
  const reloader = createReloader({
    reload: () => (state.reloads += 1),
    blocked: () => state.blocked,
    later: (callback) => state.timers.push(callback),
  });
  const close = () => state.timers.shift()();
  return { state, reloader, close };
};

test("the first change reloads at once; later ones in its second reload once after it", () => {
  const { state, reloader, close } = setup();
  reloader.changed();
  assert.equal(state.reloads, 1);
  reloader.changed();
  reloader.changed();
  assert.equal(state.reloads, 1);
  close();
  assert.equal(state.reloads, 2);
  close();
  reloader.changed();
  assert.equal(state.reloads, 3);
});

test("a change waits while the page is busy and reloads once it is free", () => {
  const { state, reloader } = setup({ blocked: true });
  reloader.changed();
  reloader.changed();
  assert.equal(state.reloads, 0);
  reloader.freed();
  assert.equal(state.reloads, 0);
  state.blocked = false;
  reloader.freed();
  assert.equal(state.reloads, 1);
  reloader.freed();
  assert.equal(state.reloads, 1);
});

test("only a reload's answer comes too late, and only while the page is busy", () => {
  const reload = { request: { headers: { "X-Live-Reload": "true" } } };
  const other = { request: { headers: {} } };
  assert.equal(comesTooLate(reload, () => true), true);
  assert.equal(comesTooLate(reload, () => false), false);
  assert.equal(comesTooLate(other, () => true), false);
});

test("requests from the page name this tab; the dock's do not", () => {
  const request = (inside) => ({
    detail: { ctx: { sourceElement: { closest: () => (inside ? {} : null) }, request: { headers: {} } } },
  });
  const page = request(true);
  const dock = request(false);
  sendTab(page);
  sendTab(dock);
  assert.equal(page.detail.ctx.request.headers["X-Tab"], TAB);
  assert.equal(dock.detail.ctx.request.headers["X-Tab"], undefined);
});

test("a change this tab caused does not reload it", () => {
  let reloads = 0;
  const handle = fromOtherTab(() => (reloads += 1));
  handle({ tab: TAB });
  handle({ tab: null });
  handle({ tab: "other" });
  assert.equal(reloads, 2);
});
