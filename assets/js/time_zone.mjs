// SPDX-License-Identifier: AGPL-3.0-or-later
// Stores the reader's IANA time zone in the `tz` cookie. The server places a day's bounds in it,
// such as for the history of one day.

const NAME = "tz";
const YEAR = 365 * 24 * 60 * 60;

export function storeZone(doc = document, zone = Intl.DateTimeFormat().resolvedOptions().timeZone) {
  if (!zone) return;
  const value = `${NAME}=${encodeURIComponent(zone)}`;
  if (doc.cookie.split("; ").includes(value)) return;
  const secure = doc.location.protocol === "https:" ? "; secure" : "";
  doc.cookie = `${value}; path=/; max-age=${YEAR}; samesite=lax${secure}`;
}
