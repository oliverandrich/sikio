// SPDX-License-Identifier: AGPL-3.0-or-later
// The CSRF token for requests that change something.
// The cookie is read per request, so the token follows login(), which rotates it.
// The meta tag covers the first page, before Django has set the cookie.
export function csrfToken() {
  const cookie = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
  return cookie ? cookie[1] : document.querySelector('meta[name="csrf-token"]')?.content;
}

// Sets the X-CSRFToken header on every htmx request.
export function sendToken(event) {
  const token = csrfToken();
  if (!token) return;

  const { request } = event.detail.ctx;
  request.headers["X-CSRFToken"] = token;
  // Django prefers the field of a form to the header, and it holds the token of the page.
  request.body?.delete("csrfmiddlewaretoken");
}
