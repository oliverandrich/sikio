// SPDX-License-Identifier: AGPL-3.0-or-later
// Entry module of every page.
import {
  mountAddPasskey,
  mountRegister,
  mountSignIn,
  unmountSignIn,
} from "../ithibati/passkeys.mjs";
import { register, update } from "./behaviors.mjs";
import { TARGET, needsFullLoad } from "./page_fallback.mjs";
import { openDialog } from "./dialogs.mjs";
import { markSelected, openList, togglePanel } from "./list.mjs";
import { mountQueue } from "./queue_sort.mjs";
import { storeZone } from "./time_zone.mjs";

const hasTarget = (text) =>
  new DOMParser().parseFromString(text, "text/html").querySelector(TARGET) !== null;

document.addEventListener("htmx:after:request", (event) => {
  const { ctx } = event.detail;
  if (!needsFullLoad(ctx, hasTarget)) return;
  event.preventDefault();
  window.location.assign(ctx.response.raw.url);
});

register("[data-passkey-sign-in]", { mount: mountSignIn, unmount: unmountSignIn });
register("[data-passkey-register]", { mount: mountRegister });
register("[data-passkey-add]", { mount: mountAddPasskey });
register("#list", { mount: openList });
register("#list[data-sortable]", { mount: mountQueue });
register("#item-detail[data-entry-id]", { mount: markSelected });
register("dialog[data-modal]", { mount: openDialog });
register("[data-toggle]", {
  mount: (button) => button.addEventListener("click", () => togglePanel(button)),
});

document.addEventListener("htmx:after:swap", update);
update();
storeZone();
