# AGENTS.md

Conventions for this Django project. They apply to people and coding agents alike.

This file holds only what no single place in the code shows.
What a module does belongs in its docstring.
A warning about one place belongs there as a comment, with its reason.
Read the docstring or file header of a module before changing it.

## Layout

The project uses the [single folder layout](https://noumenal.es/notes/django/single-folder-layout/): the package `sikio` is the Django app.
Create another app only for a part with its own models and boundary. File size alone is no reason.

- `sikio/`: settings, models, views, templates, tasks, commands; `sikio/feeds/` fetches, parses and stores feeds
- `assets/`: static source files; `assets/js/app.js` is the JavaScript entry, `assets/vendor/` holds htmx and hls.js
- `sikio/styles/app.css`: the Tailwind source; `assets/css/tailwind.css` is generated
- `tests/`: the Python and browser tests; JavaScript tests lie beside their modules as `assets/js/*.test.mjs`
- `docs/`, `site-theme/`: the product site; `docs/operations.md` is the reference for operators

## Commands

Run everything through mise; `mise tasks` lists all tasks.
Run ruff and ty through `uv run` or `mise run check`, never bare: only `uv.lock` pins the version CI uses.

```bash
mise run bootstrap       # first setup: .env, dependencies, database, CSS, pre-commit hook
mise run runserver       # granian (ASGI), Tailwind and worker
mise run manage <args>   # any manage.py command, such as `test tests.test_rows`
mise run makemigrations
mise run check           # ruff and ty, untracked files included
mise run lint            # all pre-commit hooks
mise run test            # Python suite without browser tests, then the JavaScript tests
mise run test-browser    # browser tests in Chromium
mise run messages        # update and compile the German catalogue
mise run build-docs      # build the product site, failing on any warning
mise run screenshots     # take the site's pictures from a demo library
```

Tests need a running PostgreSQL server and the CREATEDB privilege.

A change is done when `mise run lint`, `mise run test` and `mise run test-browser` pass.
Write a failing test before a fix or a feature.
Check changes to templates, CSS and JavaScript in a browser too, with computed values.

## Concepts

**Shared feeds, own states.** Feeds and entries are shared by all accounts.
Subscriptions, tags, playback states, stars and saved entries belong to one account.
Library pages query entries through `library.visible()`, which also keeps other accounts' private feeds hidden.
Every entry an account sees has a `PlaybackState`, since the sidebar counts states alone.
Code that makes entries visible must create the states; tests that bake entries call `tests.utils.give_states()`.

**From feed to library.** `claim_due_feeds` queues one `refresh_feed` per due feed, and `refresh.refresh()` polls and parses it.
`store.store()` then upserts the entries and delivers new ones to the subscriptions in the same transaction.
Tasks are never retried: the feed's `next_check_at` is the schedule.
Removing an entry goes through `store.remove_entries()`, or the next refresh brings it back.
A change of queue rank takes `store.lock_queue()` before any lock on a state, which prevents deadlocks.

**Untrusted addresses.** Every feed, link and picture address comes from outside.
Every outgoing request goes through `sikio.feeds.http`, which reaches public addresses only; never use httpx2 directly.
Pages link publisher pictures through `pictures.url()`, never directly.
Show notes render through `notes.render()` only.
Feed URLs can hold tokens, so logs name a feed by its id, title or host.

**Discovery.** `feeds/discovery/` turns a link or search term into feeds and single items, for `/add/`, the extension API and the imports.
Found results travel in signed tokens, so the server keeps no state between lookup and subscription.

**Pages and swaps.** The server renders every page and htmx 4 adds interactivity; there is no SPA framework.
`base.html` boosts all links and forms: they swap `#page-content`, while `#player-dock` and `#live` beside it stay.
The player must never move in the DOM, since a moved embed loads again; CSS places it by `data-place`.
Some URLs answer with the page or a part of it by `HX-Target`; such a view varies on that header.
`register()` in `behaviors.mjs` attaches JavaScript to elements and follows every swap.

**htmx 4 is not htmx 2.** Attributes reach descendants only with the suffix `:inherited`.
Error responses are swapped too, so a view may answer an invalid form with 400.
In `DEBUG`, django-htmx shows 400, 403, 404 and 500 responses as a full page instead.

**Player sessions.** One session owns an entry at a time, and each start opens a new one.
`player.mjs` and `reporter.mjs` send numbered samples to `sikio/player.py`; `sikio/playback.py` refuses stale ones.
A start on another device or a mark by hand reaches the dock as a `playback` event.
The dock and the detail's cue render the same `_audio_face.html`, so starting playback moves nothing.
YouTube plays in its embed, behind an adapter that acts like a media element.

**Live updates.** Every page of an account holds one server-sent event stream on `user:<pk>`, through [django-pg-sse](https://django-pg-sse.readthedocs.io/).
`sikio/live.py` sends all events except import results, after the commit.
After a change to what lists hold, call `live.changed()`; modules that `sikio.live` imports send `signals.library_changed` instead.
Pages marked `data-live-reload` then load again, except in the tab that made the change.

**Accounts.** Accounts have no password: they sign in with passkeys through [django-ithibati](https://django-ithibati.readthedocs.io/) and join by invitation.
`ACCOUNT_IDENTITY` decides whether a username or an email address names them, so code reads `User.USERNAME_FIELD`.
Views that change an account's security use `ithibati.confirmation.confirmation_required`.
`sikio/templates/ithibati/` overrides the package's pages; keep their data attributes and `{% csrf_attributes %}` in step with it.

**Two processes.** `web` and `worker` run from one image; only `web` migrates and serves HTTP.
Several workers may run, and a killed worker leaves its task unfinished.
Keep tasks short and idempotent, and split long work into several.

**Extension API.** `/api/v1/` is a contract with the separate project sikio-extension.
Keep its paths, parameters and JSON shapes; `docs/api.md` documents them.

## When you add something

| New | Also needs |
| --- | --- |
| Setting | An environment variable with a development default in `settings.py`, a row in `docs/operations.md`; a check in `checks.py`, registered in `apps.py`, if a value can be wrong |
| Text | `mise run messages`, then the German translation |
| Source file | The SPDX line; `mise run license --fix` adds it, also to migrations |
| Member page | `member.html` as base, `login_required`, an `h1`, and the block `back` if its parent is not the library; `data-live-reload` if it lists library data |
| Dialog of a list | A class in `dialogs.py` and a template that extends `dialogs/base.html` |
| JavaScript behaviour | `register()` in `app.js`, a `*.test.mjs` beside the module |
| Key | `reader_keys.mjs` or `player_keys.mjs`, `_shortcuts.html`, the table in `docs/guide/library.md` |
| Live event | A sender in `live.py`, a handler in `app.js` |
| Stream topic | A case in `events.can_subscribe()`; other topics stay closed |
| Recurring task | `DEFAULT_SCHEDULES` in `schedules.py`, the task table in `docs/operations.md` |
| Model in the admin | A group in `admin_site.py`, a translated `verbose_name` per field, `SikioCreates` if Sikio creates the rows |
| Account preference | `SettingsForm`, `settings.html`, `SikioUserAdmin`, and `transfer.py` for moving a library |
| Subscription setting | `SubscriptionForm`, `library.configure()`, `library.Source` and `transfer.py` |
| Platform | `FeedKind`, a module in `discovery/`, the parser, a field in `Platforms`, `KINDS` in `sources.py` with its rule in `app.css`, `ORIGINAL_LABELS` in `detail.py`, `docs/guide/sources.md`, `docs/api.md` |
| External origin in a page | An entry in `SECURE_CSP` with its reason |
| Colour, or a changed one | Light and dark values in `app.css`, `assets/css/admin.css` and `docs/assets/css/site.css`; `--color-ground` also in `base.html` and `manifest.webmanifest` |
| Visible change | `CHANGELOG.md`, `docs/guide/`, and `mise run screenshots` with the new `docs/assets/shots` |
| Release | A section in `CHANGELOG.md` and its `X.Y` in every `docs/compose*.yaml` |

## Interface

- From `lg` a page shows the sidebar, the list and the detail side by side. Below `lg` the library page is the home, and there are no bars.
- Below `lg` every other page has a round button back to its parent at the top left; a list's or an item's actions move into the round `…` menu.
- Name colours by role, such as `bg-ground` and `text-muted`, never by hue. Amber marks what is new or playing.
- Style with plain Tailwind utilities, without daisyUI. Reuse those in `app.css`, such as `phone-button`, `text-link` and `settings-row`.
- Icons come from `{% lucide %}`. An icon button carries an `aria-label`.
- Outcomes and notices appear in an element with `role="status"`. A question before an action is a dialog, never `confirm()`.
- Use `<dialog>`, `<details data-menu>` and invoker commands before writing JavaScript.
- An item's actions, the dialogs and the settings also work without htmx, through a redirect or a full page.
- Empty states name what a list would hold and give no instructions.
- German texts use Eintrag, Bibliothek, Verlauf, Abo, Favoriten, Queue and Inbox.

## Conventions

- Views are sync functions unless they wait, such as a stream.
- Code that runs at import translates with `gettext_lazy`, code per request with `gettext`. Forms live in `forms.py` for that reason.
- Templates use `{% translate %}`, `{% static %}` and `{% lucide %}` without `{% load %}`. Reference static files only through `{% static %}`.
- Every page, error pages included, extends `base.html`. Templates carry no inline script and no `hx-on`, which the security policy blocks.
- Build library URLs with `paths.library_path()`; they name things by id and slug, and reading takes the id only.
- Write management commands with `@command()` from `sikio/management/base.py`.
- Tests reach no network: `tests.utils.feed_server()` answers feed requests, and `page.route` those of the browser.
- Browser tests subclass `tests.browser.BrowserTestCase`. Wait with its `settle()`, not with `networkidle`.
- In `docs/`, a list needs a blank line above it, and nested content four spaces.

## Decisions

- **PostgreSQL only.** Live events use `NOTIFY`, claims use `SKIP LOCKED`, the cache table is `UNLOGGED` and the search uses trigrams. In return, Sikio needs no Redis and no message broker.
- **One settings module.** The environment alone tells deployments apart. `settings.py` checks at most a value's type and range, so tests can evaluate it with almost any environment; `checks.py` refuses wrong values.
- **ASGI everywhere.** Event streams need it, so development, browser tests and production all run granian.
- **No Node.js build.** Tailwind and esbuild run as standalone binaries, and node only runs the JavaScript tests. Development loads the modules unbundled; `collectstatic` bundles them.
- **No access log.** Query strings can hold tokens and user agents identify visitors, so request lines name only method and path.
- **The product site asks no other host.** Fonts are local, and its pictures show invented sources, never a publisher's artwork.
