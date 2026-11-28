// SPDX-License-Identifier: AGPL-3.0-or-later
import assert from "node:assert/strict";
import { test } from "node:test";

import { CONFIRM_MS, mountShare, share } from "./share.mjs";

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

// A share button stand-in; `status` is its status line.
class FakeButton extends EventTarget {
  constructor() {
    super();
    this.dataset = {
      shareUrl: LINK.url,
      shareTitle: LINK.title,
      copied: "Link copied.",
      failed: "The link could not be copied.",
      copyLabel: "Copy link",
    };
    this.attributes = { "aria-controls": "share-status", "aria-label": "Share", title: "Share" };
    this.status = { textContent: "" };
    globalThis.document = { getElementById: (id) => (id === "share-status" ? this.status : null) };
  }
  getAttribute(name) {
    return this.attributes[name];
  }
  setAttribute(name, value) {
    this.attributes[name] = value;
  }
}

// Clicks `button` and waits for its handler to settle.
const press = async (button) => {
  button.dispatchEvent(new Event("click"));
  for (let turn = 0; turn < 5; turn++) await Promise.resolve();
};

test("without a sheet the button names copying", () => {
  const button = new FakeButton();
  mountShare(button, navigator({ sheet: false }));
  assert.equal(button.dataset.mode, "copy");
  assert.equal(button.attributes["aria-label"], "Copy link");
  assert.equal(button.attributes.title, "Copy link");
});

test("with a sheet the button names sharing", () => {
  const button = new FakeButton();
  mountShare(button, navigator());
  assert.equal(button.dataset.mode, undefined);
  assert.equal(button.attributes["aria-label"], "Share");
});

test("a copy shows its outcome for two seconds and tells screen readers", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const button = new FakeButton();
  mountShare(button, navigator({ sheet: false }));
  await press(button);
  assert.equal(button.dataset.outcome, "copied");
  assert.equal(button.status.textContent, "Link copied.");
  t.mock.timers.tick(CONFIRM_MS);
  assert.equal(button.dataset.outcome, undefined);
});

test("a failure shows its outcome, and a share leaves the button alone", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const failing = new FakeButton();
  mountShare(failing, navigator({ sheet: false, clipboard: false }));
  await press(failing);
  assert.equal(failing.dataset.outcome, "failed");
  assert.equal(failing.status.textContent, "The link could not be copied.");
  const sharing = new FakeButton();
  mountShare(sharing, navigator());
  await press(sharing);
  assert.equal(sharing.dataset.outcome, undefined);
});
