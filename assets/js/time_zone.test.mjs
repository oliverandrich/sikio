// SPDX-License-Identifier: AGPL-3.0-or-later
import assert from "node:assert/strict";
import { test } from "node:test";

import { storeZone } from "./time_zone.mjs";

const page = (cookie = "", protocol = "https:") => ({ cookie, location: { protocol } });

test("stores the zone in a cookie for a year", () => {
  const doc = page();
  storeZone(doc, "Europe/Berlin");
  assert.equal(doc.cookie, "tz=Europe%2FBerlin; path=/; max-age=31536000; samesite=lax; secure");
});

test("leaves out secure over plain HTTP", () => {
  const doc = page("", "http:");
  storeZone(doc, "UTC");
  assert.equal(doc.cookie, "tz=UTC; path=/; max-age=31536000; samesite=lax");
});

test("writes nothing when the cookie holds the zone already", () => {
  const doc = page("csrftoken=x; tz=Europe%2FBerlin");
  storeZone(doc, "Europe/Berlin");
  assert.equal(doc.cookie, "csrftoken=x; tz=Europe%2FBerlin");
});

test("writes nothing without a zone", () => {
  const doc = page();
  storeZone(doc, "");
  assert.equal(doc.cookie, "");
});
