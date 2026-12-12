# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project adheres to
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

A version that asks something of the operator says so under **Upgrading**: a migration, a new
or changed setting, a step to take before or after the update. The `web` container migrates
its database as it starts; back up the database before every update.
Its own section becomes the version's release notes.

## [Unreleased]

### Changed

- The worker also queues the recurring tasks, such as the feed checks. The `scheduler` process
  is gone.
- Administrators change or disable the recurring tasks in the admin under **Scheduled tasks**.

### Upgrading

- Remove the `scheduler` service from your compose file before you pull. The image no longer
  knows the command and the container would restart without end.
  [docs/compose.yaml](docs/compose.yaml) shows the setup.
- The `web` container's migration creates the schedules, in `TIME_ZONE`.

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
  again; see [Using Sikio](docs/usage.md#moving-to-another-sikio).
- Browser extensions connect again, since their tokens do not carry over.

[Unreleased]: https://github.com/oliverandrich/sikio/compare/v0.10.0...HEAD
[0.10.0]: https://github.com/oliverandrich/sikio/releases/tag/v0.10.0
