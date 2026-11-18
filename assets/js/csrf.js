// SPDX-License-Identifier: AGPL-3.0-or-later
// Sets the X-CSRFToken header on every htmx request.
// The cookie is read per request, so the header follows login(), which rotates the token.
// The meta tag covers the first page, before Django has set the cookie.
document.addEventListener("htmx:config:request", (event) => {
  const cookie = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
  const fallback = document.querySelector('meta[name="csrf-token"]')?.content;
  event.detail.ctx.request.headers["X-CSRFToken"] = cookie ? cookie[1] : fallback;
});
