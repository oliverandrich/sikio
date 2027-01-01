# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project adheres to
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

A version that asks something of the operator says so under **Upgrading**: a migration, a new
or changed setting, a step to take before or after the update. The `web` container migrates
its database as it starts; back up the database before every update.
Its own section becomes the version's release notes.

## [Unreleased]

## [0.18.0] - 2027-01-01

### Changed

- Sikio runs on [granian 3](https://github.com/emmett-framework/granian/releases/tag/v3.0.0).

### Fixed

- A form of an open page works after a sign-in in another tab.
  Before, it got a 403 response until the page loaded again.

### Upgrading

- Only if you set `GRANIAN_BACKPRESSURE`: it now limits the requests per worker that wait for Python.
  Open event streams no longer count, so remove the variable if you raised it for them.

## [0.17.1] - 2026-12-25

### Fixed

- The address of a conference's folder on media.ccc.de, such as `/b/congress/2025`, leads to the conference.
  Before, it offered a podcast without episodes.

## [0.17.0] - 2026-12-25

### Added

- Sikio subscribes to the conferences of [media.ccc.de](https://media.ccc.de/), such as the Chaos Communication Congress.
  Paste the address of a conference, even before its first talk is released.
  The address of a talk also offers that talk alone.
  The search on **Add a source** finds its talks and conferences.
  A talk plays in its original language, and **Sound only** plays its audio file.
  Administrators switch media.ccc.de off under **Platforms** in the admin.
- The extension API names these sources with the new `kind` `ccc`.
- A page that embeds one episode in Podigee's player offers that episode and its podcast,
  on **Add a source** and in the browser extension.
  Before, a site that links an older feed offered that feed alone.

### Upgrading

- The migration `0018_ccc` adds the platform media.ccc.de, which is switched on.

## [0.16.0] - 2026-12-24

### Added

- **About Sikio** shows the running version, the license and the link to the source code.
  The account menu and the library's page on a phone lead there.
  Only signed-in accounts see the version.

### Changed

- The name and the icon of a source above an item lead to the source's list.
- The admin carries Sikio's name and colours, in light and dark.
- The admin groups its models by task: accounts, sources, libraries and system.
  It no longer shows Django's groups and single permissions.
  It no longer offers passwords, and its field names are translated.
  It no longer adds feeds, items, blocks, subscriptions, tags or playback states by hand.
- The link to the source code moved from every page to **About Sikio**.
- The account menu groups its entries: library and account, help, signing out.
- `manage.py runprodserver` replaces `manage.py serve`; it comes from `django-granian-asgi`.
  In development, `mise run runserver` runs granian instead of Daphne.

### Fixed

- A dialog no longer closes when the page updates itself just as the dialog opens.

### Upgrading

- The image needs no change. A setup that calls `manage.py serve` itself calls `manage.py runprodserver` now.

## [0.15.1] - 2026-12-23

### Added

- [Run Sikio on a tailnet](docs/install/tailscale.md) installs Sikio behind Tailscale, without Caddy.
  It also describes how to turn off HTTP/3 in Caddy.
  HTTP/3 can stall Safari on a tailnet.

### Fixed

- The Compose examples name the image `0.15` instead of `0.10`.
- An empty `MEDIA_ROOT` counts as unset.
  It named the project directory before, so `/media/` could serve `.env`.
- Browsers ask before they reuse an upload, so a replaced file shows at once.

## [0.15.0] - 2026-12-23

### Added

- Sikio subscribes to DjangoTV's conferences, years, podcasts, meetups and tutorials.
  Paste the address of the page; its videos play from YouTube.
  Administrators switch DjangoTV off under **Platforms** in the admin.
- The extension API names these sources with the new `kind` `djangotv`.
- A link to a video's page on DjangoTV or PyVideo leads to its YouTube video and channel.
  `/add/` and the extension API's `lookup` offer both.

### Changed

- A page loads Sikio's JavaScript as one file instead of 28.
  A single hanging request, as seen in Safari behind Tailscale, now stops a page less often.
- Sikio requires django-pg-sse 0.9.0.
- Sikio requires django-ithibati 0.2.0.
- Deleting a passkey asks for a recent confirmation, like adding one.
- Withdrawn invitations count towards the twenty a member may create in 24 hours.
- `mise run runserver` serves ASGI through Daphne, with Tailwind and the worker.
  Live updates work there, and `breakpoint()` stops in the terminal.
- `mise run debugserver` and `mise run serve` are gone; `manage.py serve` remains for production.

### Fixed

- Subscribing on `/add/` and changing the language keep the player and the live updates.
  Both replaced the whole page before, so playback stopped.
- The notice about `SITE_URL` goes away once a slow YouTube embed connects.
- Feeds and pages are fetched with gzip, so YouTube links work on a slow line as well.
  The size limits count the decompressed bytes.
- An event sent while a page loads, before its stream connects, now reaches the page.
- A page whose stream failed to connect, such as during an update, now connects once the server is back.
- The sign-in button is dimmed until a press works.
- Signing in with a recovery code leads to the page that asked for the sign-in.

### Upgrading

- django-ithibati 0.2.0 brings the migration `0004_invitation_withdrawn_at`.
  It adds an empty column.
- The migration `0014_djangotv` adds the platform DjangoTV, which is switched on.
  `0015_feed_overflow` adds empty columns for its feeds.

## [0.14.1] - 2026-12-19

### Changed

- Sikio requires django-pg-sse 0.7.0, psycopg 3.3.10 and environs 15.3.0 as minimum versions.

## [0.14.0] - 2026-12-14

### Added

- The extension API's `lookup` names the item's publication time and duration, and the path of
  the picture Sikio shows of the item and of each source, for the extension's popup.
- `GET /api/v1/pictures/<reference>` serves the pictures `lookup` names. Sikio fetches them, so
  publishers never see the browser.

## [0.13.0] - 2026-12-14

### Added

- A browser extension can connect through an ordinary tab. Sikio then sends the code to its own
  page `/extension/connected`, under `SITE_URL`, in the address's fragment.
  Firefox missed the redirect to its extension address after a passkey sign-in in the sign-in
  window.

## [0.12.2] - 2026-12-14

### Security

- Django 6.1.4 fixes, among others, an SQL injection in `Range` and `In` lookups.
  Sikio requires it as the minimum version.

### Changed

- django-ithibati 0.1.2 checks the mail backend only under `check --deploy`.

## [0.12.1] - 2026-12-13

### Changed

- The version comes from the git tag; the image carries it in its package metadata.

### Fixed

- The admin no longer offers to add accounts; its form answered 500. Accounts join by invitation.

## [0.12.0] - 2026-12-13

### Changed

- Accounts come from the package django-ithibati instead of an app inside Sikio.
- A sign-in with a passkey counts as the confirmation that sensitive pages and the admin ask for.
- Addressed accounts keep their address in `email`; `username` stays empty for them.
- New recovery codes have a copy button. Continue waits until they are copied or saved otherwise.

### Upgrading

- Migration 0013 moves addresses from `username` to `email` when `ACCOUNT_IDENTITY=email`.
  It also stores existing addresses in lower case. Back up the database first.
- Keep `ACCOUNT_IDENTITY` as it was. A changed value makes `migrate` stop with `ithibati.E002`.
- 0013 stops before any change when an account holds the other form, an invalid address,
  or an address another account shares.
  Its message names them; correct them in the database, then start `web` again.

## [0.11.0] - 2026-12-12

### Added

- On a phone, the library is the home page, with a search of every item and the account links.
  Every other page has a round button back to its parent.
- Administrators change or disable the recurring tasks in the admin under **Scheduled tasks**.

### Changed

- On a phone, a list's actions and an item's actions sit in their menus, and an add button
  floats above the list. The tab bar is gone.
- The worker also queues the recurring tasks, such as the feed checks. The `scheduler` process
  is gone.
- Sikio serves static files with an ETag and in compressed copies.

### Upgrading

- Remove the `scheduler` service from your compose file before you pull. The image no longer
  knows the command and the container would restart without end.
  [docs/compose.yaml](docs/compose.yaml) shows the setup.
- The `web` container's migration creates the schedules, in `TIME_ZONE`.
- The tag `0.10` does not move to this version. Change the tag to `0.11` or `0.11.0`.

## [0.10.0] - 2026-12-05

### Changed

- Sikio is rewritten in Django. It keeps the library, the player, the sources and the extension
  API of 0.9.1. The Elixir version is no longer maintained.
- The image runs granian with web, worker and scheduler as separate containers.
  [docs/compose.yaml](docs/compose.yaml) shows the setup.
- Administrators work in the Django admin under `/admin/`, which asks for a passkey.
- The settings are new. [Operations](docs/operations.md) lists every one of them.

### Upgrading

- 0.10.0 does not read the database of 0.9.1. Run it with a new, empty database.
- The image tag `latest` moves to 0.10.0. An instance that pulls `latest` starts empty until its
  members import their libraries. Pin `0.9.1` to stay on the Elixir version until the move.
- Before the move, each member exports their library in 0.9.1 under **Move your library** on
  the subscriptions page.
- Claim the new instance with `docker compose exec web python manage.py claim`, as
  [Run Sikio with Docker](docs/install/docker.md) describes.
- Invite each member. Passkeys of 0.9.1 do not carry over, so members create new ones.
- Each member imports the file under **Move your library**. The import fetches every source
  again; see [Using Sikio](docs/guide/subscriptions.md#moving-to-another-sikio).
- Browser extensions connect again, since their tokens do not carry over.

[Unreleased]: https://github.com/oliverandrich/sikio/compare/v0.18.0...HEAD
[0.18.0]: https://github.com/oliverandrich/sikio/compare/v0.17.1...v0.18.0
[0.17.1]: https://github.com/oliverandrich/sikio/compare/v0.17.0...v0.17.1
[0.17.0]: https://github.com/oliverandrich/sikio/compare/v0.16.0...v0.17.0
[0.16.0]: https://github.com/oliverandrich/sikio/compare/v0.15.1...v0.16.0
[0.15.1]: https://github.com/oliverandrich/sikio/compare/v0.15.0...v0.15.1
[0.15.0]: https://github.com/oliverandrich/sikio/compare/v0.14.1...v0.15.0
[0.14.1]: https://github.com/oliverandrich/sikio/compare/v0.14.0...v0.14.1
[0.14.0]: https://github.com/oliverandrich/sikio/compare/v0.13.0...v0.14.0
[0.13.0]: https://github.com/oliverandrich/sikio/compare/v0.12.2...v0.13.0
[0.12.2]: https://github.com/oliverandrich/sikio/compare/v0.12.1...v0.12.2
[0.12.1]: https://github.com/oliverandrich/sikio/compare/v0.12.0...v0.12.1
[0.12.0]: https://github.com/oliverandrich/sikio/compare/v0.11.0...v0.12.0
[0.11.0]: https://github.com/oliverandrich/sikio/compare/v0.10.0...v0.11.0
[0.10.0]: https://github.com/oliverandrich/sikio/releases/tag/v0.10.0
