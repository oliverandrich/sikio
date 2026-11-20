// SPDX-License-Identifier: AGPL-3.0-or-later
// Dialogs of the list head. The server renders them; their Cancel buttons close them natively.

// Opens a dialog as a modal, which keeps the focus inside and closes on Escape.
// A page without JavaScript renders the dialog open; a modal needs showModal() instead.
export function openDialog(dialog) {
  if (dialog.open) dialog.close();
  dialog.showModal();
}

