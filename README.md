<h1>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/wordmark-dark.svg">
    <img src="docs/assets/wordmark-light.svg" alt="Sikio" height="64">
  </picture>
</h1>

**Your time. Your queue.**

*Sikio* is Swahili for "ear" ([word origin](https://en.wiktionary.org/wiki/sikio)).
Sikio is a self-hosted media library for podcasts, YouTube, PeerTube, the Mediathek, DjangoTV and media.ccc.de.
You choose what enters your lists and mark what you have heard or watched.

![The queue with a video's chapters beside it and a podcast playing in the corner](docs/assets/shots/library-light.webp)

## What it does

- Subscribes to podcasts, YouTube and PeerTube channels, Mediathek series and the conferences of DjangoTV and media.ccc.de.
  One field takes a feed, a website, a channel or video link, or a search term.
- Searches Apple Podcasts, YouTube, PeerTube, the Mediathek and media.ccc.de, without an API key.
- Saves a single episode or video to the queue or the inbox without a subscription.
- Keeps an inbox of new items, a queue in your own order, a history and favourites.
- Plays podcasts, PeerTube videos and Mediathek programmes in its own player.
  YouTube videos play in their privacy-enhanced embed.
  Playback continues while you browse, and each item keeps its position.
- Follows every source through its public feed and downloads no audio or video.
  Google's hub announces new YouTube videos as they appear.
- Imports and exports OPML, and moves a whole library to another Sikio.
- Connects to a browser extension that adds what you are looking at.
- Serves a small group on one instance.
  Accounts sign in with passkeys and join by invitation.

[Using Sikio](docs/guide/index.md) explains the library, playback and supported sources.

## Install it

Sikio runs as a container image beside PostgreSQL, behind a proxy such as Caddy.
[Run Sikio with Docker](docs/install/docker.md) covers it up to a claimed instance.
[Run Sikio on a tailnet](docs/install/tailscale.md) keeps it private to your Tailscale network, without a public address.
[Operations](docs/operations.md) documents every setting, the logs, updates and backups.

## Develop it

You need [mise](https://mise.jdx.dev) and a running PostgreSQL server.

```sh
mise trust
mise run bootstrap
mise run manage claim
mise run runserver
```

`bootstrap` writes `.env`, installs the dependencies, creates and migrates the database, and builds the CSS.
`claim` prints an invitation for the first account.
Open it on **http://localhost:8000** and create your first passkey.
[AGENTS.md](AGENTS.md) holds the project's conventions and its main `mise run` tasks.

Sikio was generated from [django-project-starter](https://github.com/oliverandrich/django-project-starter).
`copier update` pulls the starter's later changes into it.

## Documentation

- [Using Sikio](docs/guide/index.md): sources, the library, playback and administration.
- [Run Sikio with Docker](docs/install/docker.md): installation up to a claimed instance.
- [Run Sikio on a tailnet](docs/install/tailscale.md): a private installation behind Tailscale, without Caddy.
- [Operations](docs/operations.md): settings, logs, accounts, updates and background work.
- [Authentication](docs/authentication.md): passkeys, invitations and browser extensions.
- [Extension API](docs/api.md): the browser extension's sign-in and requests.
- [Localization](docs/localization.md): languages and translations.
- [Changelog](CHANGELOG.md): changes per version and the steps each update needs.

## License

Copyright (C) 2026 Oliver Andrich and contributors

Sikio is free software, licensed under the GNU Affero General Public License
version 3 or later (`AGPL-3.0-or-later`). See [LICENSE](LICENSE) for the full text.

Sikio is network-facing software, so AGPL section 13 applies.
A hosted instance must offer its source, modifications included, to its users.
The page **About Sikio** links to it.
[Operations](docs/operations.md#settings) names the setting, `SOURCE_URL`, for a modified version.
