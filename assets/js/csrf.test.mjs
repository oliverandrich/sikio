// SPDX-License-Identifier: AGPL-3.0-or-later
import assert from "node:assert/strict";
import { test } from "node:test";

import { csrfToken, sendToken } from "./csrf.mjs";

// A document with `cookie` and, when given, the fallback meta tag.
const page = (cookie, meta = null) => {
  globalThis.document = {
    cookie,
    querySelector: () => (meta === null ? null : { content: meta }),
  };
};

test("the token comes from the cookie", () => {
  page("theme=dark; csrftoken=abc; other=1", "fallback");
  assert.equal(csrfToken(), "abc");
});

test("before the cookie exists, the meta tag gives the token", () => {
  page("theme=dark", "fallback");
  assert.equal(csrfToken(), "fallback");
});

test("every htmx request carries the token as a header", () => {
  page("csrftoken=abc");
  const event = { detail: { ctx: { request: { headers: {} } } } };
  sendToken(event);
  assert.equal(event.detail.ctx.request.headers["X-CSRFToken"], "abc");
});
