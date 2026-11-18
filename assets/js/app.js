// SPDX-License-Identifier: AGPL-3.0-or-later
// Entry module of every page.
import { update } from "./behaviors.mjs";
import { TARGET, needsFullLoad } from "./page_fallback.mjs";

const hasTarget = (text) =>
  new DOMParser().parseFromString(text, "text/html").querySelector(TARGET) !== null;

document.addEventListener("htmx:after:request", (event) => {
  const { ctx } = event.detail;
  if (!needsFullLoad(ctx, hasTarget)) return;
  event.preventDefault();
  window.location.assign(ctx.response.raw.url);
});

document.addEventListener("htmx:after:swap", update);
update();
