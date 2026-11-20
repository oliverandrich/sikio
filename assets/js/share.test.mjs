// SPDX-License-Identifier: AGPL-3.0-or-later
import assert from "node:assert/strict";
import { test } from "node:test";

import { share } from "./share.mjs";

const LINK = { title: "Episode", url: "https://example.org/1" };

// A navigator whose share sheet throws `failure`, or is missing; `copies` records the clipboard.
const navigator = ({ sheet = true, failure = null, clipboard = true } = {}) => {
  const copies = [];
  return {
    copies,
    share: sheet
      ? async () => {
          if (failure) throw Object.assign(new Error(failure), { name: failure });
        }
      : undefined,
    clipboard: clipboard
      ? {
          writeText: async (text) => copies.push(text),
        }
      : undefined,
  };
};

test("the share sheet takes the link", async () => {
  assert.equal(await share(LINK, navigator()), "shared");
});

test("closing the sheet or a second click leaves it alone", async () => {
  for (const failure of ["AbortError", "InvalidStateError"]) {
    assert.equal(await share(LINK, navigator({ failure })), "shared");
  }
});

test("without a sheet, or when it is refused, the address is copied", async () => {
  for (const browser of [navigator({ sheet: false }), navigator({ failure: "NotAllowedError" })]) {
    assert.equal(await share(LINK, browser), "copied");
    assert.deepEqual(browser.copies, [LINK.url]);
  }
});

test("another failure or no clipboard fails", async () => {
  assert.equal(await share(LINK, navigator({ failure: "TypeError" })), "failed");
  assert.equal(await share(LINK, navigator({ sheet: false, clipboard: false })), "failed");
});
