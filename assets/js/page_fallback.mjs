// SPDX-License-Identifier: AGPL-3.0-or-later
// A boosted response without #page-content, such as Django's debug error page, would remove
// the swap target. The browser loads such a response as a full page instead.

export const TARGET = "#page-content";

// ctx is htmx's request context; hasTarget(text) tells whether the response holds TARGET.
export function needsFullLoad(ctx, hasTarget) {
  if (ctx.select !== TARGET || ctx.swap === "none" || !ctx.text) return false;
  return !hasTarget(ctx.text);
}
