// SPDX-License-Identifier: AGPL-3.0-or-later
import assert from "node:assert/strict";
import { test } from "node:test";

import { signIn } from "./passkeys.mjs";

globalThis.document = { cookie: "csrftoken=token-1", querySelector: () => null };

function element(next = "") {
  const message = { textContent: "" };
  return {
    message,
    dataset: {
      optionsUrl: "/auth/authentication/options/",
      verifyUrl: "/auth/authentication/",
      next,
      refused: "refused",
      failed: "failed",
    },
    querySelector: (selector) => (selector === "[data-passkey-message]" ? message : null),
  };
}

function environment({ verify = { status: 200, body: { redirect: "/queue" } }, get } = {}) {
  const requests = [];
  const calls = { get: [], assigned: null };
  return {
    requests,
    calls,
    deps: {
      fetch: async (url, init) => {
        requests.push({ url, init, body: JSON.parse(init.body) });
        const answer = url.includes("options") ? { status: 200, body: { challenge: "c" } } : verify;
        return { ok: answer.status < 400, status: answer.status, json: async () => answer.body };
      },
      credentials: {
        get: get ?? (async (options) => {
          calls.get.push(options);
          return { toJSON: () => ({ id: "credential" }) };
        }),
      },
      PublicKeyCredential: { parseRequestOptionsFromJSON: (json) => ({ parsed: json }) },
      location: { assign: (url) => (calls.assigned = url) },
    },
  };
}

test("a passkey signs in and follows the redirect", async () => {
  const { requests, calls, deps } = environment();
  await signIn(element("/queue"), "optional", new AbortController().signal, deps);
  assert.equal(requests[0].url, "/auth/authentication/options/");
  assert.deepEqual(calls.get[0].publicKey, { parsed: { challenge: "c" } });
  assert.equal(calls.get[0].mediation, "optional");
  assert.deepEqual(requests[1].body, { credential: { id: "credential" }, next: "/queue" });
  assert.equal(requests[1].init.headers["X-CSRFToken"], "token-1");
  assert.equal(calls.assigned, "/queue");
});

test("a refused passkey shows a message and stays on the page", async () => {
  const { calls, deps } = environment({ verify: { status: 400, body: { error: "passkey_refused" } } });
  const target = element();
  await signIn(target, "optional", new AbortController().signal, deps);
  assert.equal(target.message.textContent, "refused");
  assert.equal(calls.assigned, null);
});

test("an aborted request ends quietly", async () => {
  const abort = Object.assign(new Error("aborted"), { name: "AbortError" });
  const { requests, deps } = environment({ get: async () => Promise.reject(abort) });
  const target = element();
  await signIn(target, "conditional", new AbortController().signal, deps);
  assert.equal(requests.length, 1, "no verification after an abort");
  assert.equal(target.message.textContent, "");
});

test("a cancelled ceremony asks to try again", async () => {
  const cancelled = Object.assign(new Error("no"), { name: "NotAllowedError" });
  const { deps } = environment({ get: async () => Promise.reject(cancelled) });
  const target = element();
  await signIn(target, "optional", new AbortController().signal, deps);
  assert.equal(target.message.textContent, "failed");
});
