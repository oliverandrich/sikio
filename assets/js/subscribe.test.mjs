// SPDX-License-Identifier: AGPL-3.0-or-later
import assert from "node:assert/strict";
import { test } from "node:test";

import { mountSubscribe } from "./subscribe.mjs";

test("opening the dialog takes the row's token and title", () => {
  const token = { value: "" };
  const heading = { textContent: "" };
  const dialog = new EventTarget();
  dialog.querySelector = (selector) => (selector === "[name=token]" ? token : heading);
  mountSubscribe(dialog);
  const opened = new Event("command");
  opened.command = "show-modal";
  opened.source = { dataset: { token: "signed", title: "Late Hours" } };
  dialog.dispatchEvent(opened);
  assert.deepEqual([token.value, heading.textContent], ["signed", "Late Hours"]);
  const closed = new Event("command");
  closed.command = "close";
  closed.source = { dataset: {} };
  dialog.dispatchEvent(closed);
  assert.equal(token.value, "signed");
});
