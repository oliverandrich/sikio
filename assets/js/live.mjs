// SPDX-License-Identifier: AGPL-3.0-or-later
// The account's server-sent events in #live, which base.html opens beside the dock. hx-sse
// dispatches each named event on the stream element with its JSON in event.detail.data.

// Passes each event named in `handlers` to its handler as parsed JSON.
export function listen(stream, handlers) {
  for (const [name, handle] of Object.entries(handlers)) {
    stream.addEventListener(name, (event) => handle(JSON.parse(event.detail.data)));
  }
}
