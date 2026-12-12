// SPDX-License-Identifier: AGPL-3.0-or-later
// The browser half of the passkey ceremonies. The page's markup names the endpoints and the
// messages in data attributes; this module holds no text of its own.

// The element carries the CSRF header and token from the {% csrf_attributes %} tag, so the
// project's CSRF settings need no counterpart here.
async function postJson(fetch, dataset, url, body) {
  const response = await fetch(url, {
    method: "POST",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json", [dataset.csrfHeader]: dataset.csrfToken },
    body: JSON.stringify(body),
  });
  return { ok: response.ok, data: await response.json() };
}

const browser = () => ({
  fetch: globalThis.fetch.bind(globalThis),
  credentials: navigator.credentials,
  PublicKeyCredential: globalThis.PublicKeyCredential,
  location: window.location,
});

// One sign-in attempt. mediation is "conditional" for autofill and "optional" for the button.
export async function signIn(element, mediation, signal, deps = browser()) {
  const { dataset } = element;
  const message = element.querySelector("[data-passkey-message]");
  const options = await postJson(deps.fetch, dataset, dataset.optionsUrl, {});
  const publicKey = deps.PublicKeyCredential.parseRequestOptionsFromJSON(options.data);
  let credential;
  try {
    credential = await deps.credentials.get({ publicKey, mediation, signal });
  } catch (error) {
    // A new attempt aborts the pending one; that is not a failure.
    if (error.name !== "AbortError") message.textContent = dataset.failed;
    return;
  }
  const result = await postJson(deps.fetch, dataset, dataset.verifyUrl, {
    credential: credential.toJSON(),
    next: dataset.next,
  });
  if (result.ok) deps.location.assign(result.data.redirect);
  else message.textContent = dataset.refused;
}

const pending = new WeakMap(); // element → AbortController of its open request

function start(element, mediation) {
  pending.get(element)?.abort();
  const controller = new AbortController();
  pending.set(element, controller);
  signIn(element, mediation, controller.signal);
}

// Offers passkeys in the username field's autofill and on the button.
export async function mountSignIn(element) {
  element.querySelector("[data-passkey-button]").addEventListener("click", () => {
    start(element, "optional");
  });
  // Autofill needs a field that offers passkeys; a confirmation page has none.
  const field = element.querySelector('input[autocomplete~="webauthn"]');
  if (field && (await globalThis.PublicKeyCredential?.isConditionalMediationAvailable?.())) {
    start(element, "conditional");
  }
}

export function unmountSignIn(element) {
  pending.get(element)?.abort();
  pending.delete(element);
}

const TOKEN_KEY = "ithibati.invitation";
const ADDRESS_KEY = "ithibati.address";

// Reads a link's token from the URL fragment and removes it from the address bar, so it ends
// up neither in the history nor in a bookmark. The tab's sessionStorage keeps it under `key`
// for a second mount of the page, which finds the fragment gone, such as after a sign-in.
export function takeToken({ location, history, sessionStorage } = window, key = TOKEN_KEY) {
  const token = location.hash.slice(1);
  if (!token) return sessionStorage.getItem(key) ?? "";
  sessionStorage.setItem(key, token);
  history.replaceState(null, "", location.pathname + location.search);
  return token;
}

const browserRegistration = () => ({
  ...browser(),
  createItem: (text) => Object.assign(document.createElement("li"), { textContent: text }),
});

// Creates the account with a new passkey, then shows its recovery codes once.
export async function register(element, token, username, deps = browserRegistration()) {
  const { dataset } = element;
  const message = element.querySelector("[data-passkey-message]");
  message.textContent = "";
  const options = await postJson(deps.fetch, dataset, dataset.optionsUrl, { token, username });
  if (!options.ok) {
    message.textContent =
      options.data.error === "username_invalid" ? options.data.messages.join(" ") : dataset.invitationUnknown;
    return;
  }
  const publicKey = deps.PublicKeyCredential.parseCreationOptionsFromJSON(options.data);
  let credential;
  try {
    credential = await deps.credentials.create({ publicKey });
  } catch {
    message.textContent = dataset.failed;
    return;
  }
  const result = await postJson(deps.fetch, dataset, dataset.verifyUrl, { credential: credential.toJSON() });
  if (!result.ok) {
    message.textContent = result.data.error === "invitation_unknown" ? dataset.invitationUnknown : dataset.refused;
    return;
  }
  element.querySelector("[data-recovery-codes]").append(...result.data.recovery_codes.map(deps.createItem));
  element.querySelector("[data-continue]").href = result.data.redirect;
  element.querySelector("[data-passkey-form]").hidden = true;
  element.querySelector("[data-registered]").hidden = false;
}

// An invitation bound to an address shows it; the server refuses any other.
export async function prefill(element, token, deps = browser()) {
  if (!token) return;
  const answer = await postJson(deps.fetch, element.dataset, element.dataset.invitationUrl, { token });
  if (!answer.ok || !answer.data.identifier) return;
  const field = element.querySelector("#username");
  field.value = answer.data.identifier;
  field.readOnly = true;
}

export function mountRegister(element) {
  const token = takeToken();
  // A failed lookup leaves the field open; the server still refuses another address.
  prefill(element, token).catch(() => {});
  element.querySelector("[data-passkey-form]").addEventListener("submit", (event) => {
    event.preventDefault();
    register(element, token, event.target.elements.username.value);
  });
}

// Adds a passkey to the signed-in account. Without a recent confirmation the server names
// the confirm page, which leads back here.
export async function addPasskey(element, deps = browser()) {
  const { dataset } = element;
  const message = element.querySelector("[data-passkey-message]");
  message.textContent = "";
  const options = await postJson(deps.fetch, dataset, dataset.optionsUrl, {});
  if (!options.ok) {
    if (options.data.redirect) deps.location.assign(options.data.redirect);
    else message.textContent = dataset.failed;
    return;
  }
  const publicKey = deps.PublicKeyCredential.parseCreationOptionsFromJSON(options.data);
  let credential;
  try {
    credential = await deps.credentials.create({ publicKey });
  } catch {
    message.textContent = dataset.failed;
    return;
  }
  const result = await postJson(deps.fetch, dataset, dataset.verifyUrl, { credential: credential.toJSON() });
  // The confirmation may run out while the browser's dialog is open; its redirect leads back.
  if (result.ok || result.data.redirect) deps.location.assign(result.data.redirect);
  else message.textContent = dataset.refused;
}

// The address link's page: keeps the token through a sign-in and puts it into the form that
// confirms it. A result of the server ends the link in this tab.
export function addressLink(element, win = window) {
  const token = takeToken(win, ADDRESS_KEY);
  if ("done" in element.dataset) {
    win.sessionStorage.removeItem(ADDRESS_KEY);
    return;
  }
  const form = element.querySelector("#address-confirm");
  if (form) form.elements.token.value = token;
}

export function mountAddPasskey(element) {
  element.querySelector("[data-passkey-button]").addEventListener("click", () => addPasskey(element));
}
