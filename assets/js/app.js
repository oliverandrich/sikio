// SPDX-License-Identifier: AGPL-3.0-or-later
// Entry module of every page.
import {
  mountAddPasskey,
  addressLink,
  mountRegister,
  mountSignIn,
  unmountSignIn,
} from "../ithibati/passkeys.mjs";
import { mountCodes } from "../ithibati/codes.mjs";
import { register, update } from "./behaviors.mjs";
import { sendToken } from "./csrf.mjs";
import { TARGET, needsFullLoad } from "./page_fallback.mjs";
import { mountChapters } from "./chapters.mjs";
import { openDialog } from "./dialogs.mjs";
import { schedulePlacement, unwatchPlayer, watchPlayer } from "./dock_place.mjs";
import {
  busy,
  comesTooLate,
  createReloader,
  fromOtherTab,
  listen,
  reloadPage,
  sendTab,
} from "./live.mjs";
import { markSelected, mountToggle, openList, selectFirst } from "./list.mjs";
import { mountMenu, unmountMenu } from "./menu.mjs";
import { mountQueue } from "./queue_sort.mjs";
import {
  checkPlayer,
  followPlayback,
  mountAudioCue,
  mountPlayer,
  mountVideoCue,
  onPlayerKey,
  sendPlaying,
  rejoinPlayer,
  startEntry,
  unmountPlayer,
} from "./player.mjs";
import { onReaderKey } from "./reader_keys.mjs";
import { mountShare } from "./share.mjs";
import { mountSubscribe } from "./subscribe.mjs";
import { storeZone } from "./time_zone.mjs";
import { scheduleTopTitle } from "./top_title.mjs";

const hasTarget = (text) =>
  new DOMParser().parseFromString(text, "text/html").querySelector(TARGET) !== null;

document.addEventListener("htmx:config:request", sendToken);
document.addEventListener("htmx:config:request", sendPlaying);
document.addEventListener("htmx:config:request", sendTab);
document.addEventListener("htmx:after:request", (event) => {
  const { ctx } = event.detail;
  if (comesTooLate(ctx)) {
    event.preventDefault();
    // The page still lacks the change, so it loads again once it is free.
    reloader.changed();
    return;
  }
  if (!needsFullLoad(ctx, hasTarget)) return;
  event.preventDefault();
  window.location.assign(ctx.response.raw.url);
});

register("[data-passkey-sign-in]", { mount: mountSignIn, unmount: unmountSignIn });
register("[data-passkey-register]", { mount: mountRegister });
register("[data-passkey-add]", { mount: mountAddPasskey });
register("[data-address-link]", { mount: (element) => addressLink(element) });
register("[data-codes]", { mount: (element) => mountCodes(element) });
register("#list", { mount: openList });
register("#list", { mount: (list) => selectFirst(list) });
register("#list[data-sortable]", { mount: mountQueue });
register("#item-detail[data-entry-id]", { mount: markSelected });
register("dialog[data-modal]", { mount: openDialog });
register("[data-share-url]", { mount: mountShare });
register("dialog#subscribe", { mount: mountSubscribe });
register("[data-toggle]", { mount: mountToggle });
register("details[data-menu]", { mount: (menu) => mountMenu(menu), unmount: unmountMenu });
register("#player", { mount: mountPlayer, unmount: unmountPlayer });
register("#player-dock", { mount: rejoinPlayer });
const reloader = createReloader({ reload: reloadPage, blocked: busy });
const reload = fromOtherTab(() => reloader.changed());
// The dock asks after every change, its own tab's too: an unsubscribe here takes its entry too.
const checker = createReloader({ reload: checkPlayer });
register("#live", {
  mount: (stream) =>
    listen(stream, {
      playback: followPlayback,
      "library-changed": (value) => {
        checker.changed();
        reload(value);
      },
    }),
});
register("#audio-cue", { mount: mountAudioCue });
register("#item-chapters", { mount: (list) => mountChapters(list, startEntry) });
register(".video-cue[data-play-entry]", { mount: mountVideoCue });
register("#player", { mount: watchPlayer, unmount: unwatchPlayer });

document.addEventListener("htmx:after:swap", update);
document.addEventListener("htmx:after:swap", schedulePlacement);
window.addEventListener("resize", schedulePlacement);
document.addEventListener("htmx:after:swap", scheduleTopTitle);
window.addEventListener("resize", scheduleTopTitle);
window.addEventListener("scroll", scheduleTopTitle, { passive: true });
document.addEventListener("keydown", onReaderKey);
document.addEventListener("keydown", onPlayerKey);
// A dialog's close event does not bubble; the focus has moved by the next task.
document.addEventListener("close", () => reloader.freed(), true);
document.addEventListener("focusout", () => setTimeout(() => reloader.freed()));
update();
storeZone();
schedulePlacement();
scheduleTopTitle();
