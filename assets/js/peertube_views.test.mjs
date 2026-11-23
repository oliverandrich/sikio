// SPDX-License-Identifier: AGPL-3.0-or-later
import assert from "node:assert/strict";
import { test } from "node:test";

import { INTERVAL, createViews, postView } from "./peertube_views.mjs";

test("views report the position at most every ten seconds and name a seek once", () => {
  let clock = 0;
  const sent = [];
  const views = createViews({ send: (body) => sent.push(body), now: () => clock, session: "s" });
  views.playing(3.7);
  clock = INTERVAL - 1;
  views.playing(13);
  views.sought();
  clock = INTERVAL;
  views.playing(40.2);
  clock = 2 * INTERVAL;
  views.playing(50);
  assert.deepEqual(sent, [
    { currentTime: 3, sessionId: "s" },
    { currentTime: 40, sessionId: "s", viewEvent: "seek" },
    { currentTime: 50, sessionId: "s" },
  ]);
});

test("a report leaves without credentials or referrer, and a failure is dropped", async () => {
  const requests = [];
  const fetch = (url, options) => {
    requests.push([url, options]);
    return Promise.reject(new Error("offline"));
  };
  await postView("https://video.example.org/api/v1/videos/x/views", fetch)({ currentTime: 1 });
  const [[url, options]] = requests;
  assert.equal(url, "https://video.example.org/api/v1/videos/x/views");
  assert.equal(options.credentials, "omit");
  assert.equal(options.referrerPolicy, "no-referrer");
  assert.equal(options.body, '{"currentTime":1}');
});
