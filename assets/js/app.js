// SPDX-License-Identifier: AGPL-3.0-or-later
// Entry module of every page.
import { update } from "./behaviors.mjs";

const TARGET = "#page-content";

// A response without #page-content, such as Django's debug error page, would remove the swap
// target. The browser loads such a response as a full page instead.
document.addEventListener("htmx:after:request", (event) => {
  const { ctx } = event.detail;
  if (ctx.select !== TARGET || ctx.swap === "none" || !ctx.text) return;
  const page = new DOMParser().parseFromString(ctx.text, "text/html");
  if (page.querySelector(TARGET)) return;
  event.preventDefault();
  window.location.assign(ctx.response.raw.url);
});

document.addEventListener("htmx:after:swap", update);
update();
