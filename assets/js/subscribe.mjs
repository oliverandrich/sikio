// SPDX-License-Identifier: AGPL-3.0-or-later
// The add page's subscribe dialog. Every row's button opens it through an invoker command and
// names its feed in data-token and data-title; the dialog takes them before it opens.

export function mountSubscribe(dialog) {
  dialog.addEventListener("command", (event) => {
    const source = event.source;
    if (event.command !== "show-modal" || !source?.dataset.token) return;
    dialog.querySelector("[name=token]").value = source.dataset.token;
    dialog.querySelector("#subscribe-heading").textContent = source.dataset.title;
  });
}
