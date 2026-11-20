// SPDX-License-Identifier: AGPL-3.0-or-later
import assert from "node:assert/strict";
import { test } from "node:test";

import { openDialog } from "./dialogs.mjs";

const dialog = (open = false) => {
  const calls = [];
  return {
    open,
    calls,
    showModal() {
      calls.push("showModal");
      this.open = true;
    },
    close() {
      calls.push("close");
      this.open = false;
    },
  };
};

test("a loaded dialog opens as a modal", () => {
  const shown = dialog();
  openDialog(shown);
  assert.deepEqual(shown.calls, ["showModal"]);
});

test("a dialog the page rendered open becomes a modal", () => {
  const shown = dialog(true);
  openDialog(shown);
  assert.deepEqual(shown.calls, ["close", "showModal"]);
});

