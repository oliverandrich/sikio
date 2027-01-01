# AGENTS.md

Conventions for this Django project. They apply to people and coding agents alike.

## Layout

The project uses the [single folder layout](https://noumenal.es/notes/django/single-folder-layout/).
Models, views, admin, templates and commands live in the project package next to `settings.py`.
The project package is the directory named after the project.
It is itself a Django app in `INSTALLED_APPS`.
Accounts come from the package django-ithibati, the app `ithibati`; [its docs](https://django-ithibati.readthedocs.io/) cover it.
`sikio.User`, a subclass of `AbstractUser`, is `AUTH_USER_MODEL`; account fields go there.

Do not create apps by default.
Run `mise run manage startapp <name>` only when a part needs its own models and boundary.
A reusable app or a clearly separate domain justifies one. File size alone does not.

- `<package>/`: settings, URLs, views, models, admin, templates, locale, management commands
- `tests/`: the test suite
- `assets/`: static source files; `assets/css/tailwind.css` is generated
- `docker/`: Dockerfile and entrypoint for production
- `logs/`: log files of management commands, ignored by git

`sikio/templates/ithibati/` overrides ithibati's pages with Tailwind versions of the same markup.
Keep their data attributes and `{% csrf_attributes %}` in step with the package's templates.

## Commands

Run everything through mise. It pins Python and uv.

```bash
mise run bootstrap       # first setup: .env, dependencies, database, CSS, git, pre-commit hook
mise run upgrade         # upgrade all dependencies
mise run runserver       # granian (ASGI), Tailwind and worker; Ctrl-C stops all
mise run migrate
mise run makemigrations
mise run shell           # Django shell with the models imported
mise run worker          # run queued tasks and enqueue scheduled ones
mise run manage <args>   # any other manage.py command
mise run lint            # pre-commit: ruff, ty, django-upgrade, djade, license markers
mise run license --fix   # add the SPDX marker to files that lack it
mise run check           # ruff and ty alone, on tracked and untracked files
mise run test            # test suite with coverage, without the browser tests
mise run test-browser    # build the CSS, then the browser tests in Chromium, tagged browser
mise run css             # build assets/css/tailwind.css once
mise run build-docs      # build the product site into site/, failing on any warning
mise run serve-docs      # serve the product site on localhost and rebuild it on change
mise run screenshots     # take the site's pictures from a demo library
mise run messages        # update and compile the German catalogues
```

Run ruff and ty through `uv run` or `mise run check`, never bare.
A bare `ruff` or `ty` resolves through `PATH` and can be another version than `uv.lock` pins.
pre-commit and CI run the locked one, and editor extensions find it in `.venv`.

## License markers

Source files name their license in an SPDX line near the top: `SPDX-License-Identifier: AGPL-3.0-or-later`.
A copied file keeps its license statement only through this line.
`.mise/tasks/license` checks the package, `tests/`, `assets/js/`, `.mise/tasks/`, `docker/` and `manage.py`.
`[tool.license]` in `pyproject.toml` adds `assets/css/` through `extra-paths`.
An extra path that does not exist or lies outside the project stops the check.
In a git repository the check leaves out ignored files, such as the built `tailwind.css`.
The line follows a shebang or a build directive.
Django templates carry it as a `{# #}` comment in front of their first line, so it renders nothing.
Files of a type without comments, such as JSON or images, carry none.
Third-party code under `assets/vendor` and the translation catalogues are excluded.
pre-commit runs the check; `mise run license --fix` adds missing lines, also to new migrations.
After a change of the license, `--fix` replaces the license each line names.

## Done means checked

Run `mise run lint`, `mise run test` and `mise run test-browser` before calling a change done.
All three run in CI on every pull request.
CI also builds the Docker image.

## Configuration

Settings read the environment through environs, following the 12-factor approach.
`.env` holds local values and is ignored by git.
settings.py reads it, not mise, so a variable set in the shell wins over `.env`.
Variables for uv or mise themselves have no effect there.
Add new settings as environment variables with a development default.
`docs/operations.md` lists every setting for operators; add a row with each new one.
Do not add a second settings module per environment.
`SITE_URL` is the public origin, such as `https://sikio.example`; passkeys are bound to its host.
In `DEBUG` it defaults to `http://localhost:8000`.
Outside `DEBUG` the system check `sikio.E001` refuses a missing value or one without HTTPS.
The settings module raises nothing itself, so tests can evaluate it with any environment.
`FEED_POLL_MINUTES` (default 60) is the shortest interval between checks of a feed.
`sikio.E002` refuses less than 5, the schedule of `claim_due_feeds`.
`WEBSUB` (default on, off in `DEBUG`) subscribes YouTube channels at Google's hub; a hub must reach `SITE_URL`.
`SOURCE_URL` is the address of the running code's source, which `/about/` offers under AGPL section 13.
The account menu, the home and the pages of the plain layout link `/about/`; only an account sees the version there.
The invitation page has no such link, since leaving it loses the recovery codes it shows once.
It defaults to the upstream repository; a deployment of modified code sets its own.
`sikio.E004` refuses anything but an absolute http or https URL.
`PEERTUBE_SEARCH_URL` (default Sepia Search) is the index `/add/` asks for PeerTube channels and videos.
`sikio.E008` refuses anything but an https origin without port or path.
`MEDIATHEK_URL` (default the public MediathekViewWeb) is the instance asked for Mediathek feeds and searches.
`sikio.E009` refuses it like `sikio.E008`.
`ACCOUNT_IDENTITY` is `username` (default) or `email`; `sikio.E005` refuses anything else.
It names accounts or addresses them; choose it before the first account exists.
`User.USERNAME_FIELD` follows it: `username` or `email`, both unique and nullable.
ithibati reads the mode from that field, through `ithibati.conf.identifier()`.
`UsernameValidator` and `AddressValidator` from `ithibati.validators` check the two fields.
`ithibati.E002` stops `migrate` while accounts lack the field the mode names.
Migration 0013 moved addressed accounts' addresses from `username` to `email`.
ithibati labels the sign-in and invitation fields by it.
With `email`, an invitation binds an address, and ithibati mails its link through Django's mail settings.
`EMAIL_URL` names the server and `DEFAULT_FROM_EMAIL` the sender; see the mail paragraph below.
`ithibati.mail.send()` renders `ithibati/email/<name>_subject.txt`, `<name>.txt` and `<name>.html`.
Plain-text templates turn autoescaping off; the HTML template keeps it.
sikio's templates in `sikio/templates/ithibati/email/` extend ithibati's and replace the block `intro`.
`sikio` precedes `ithibati` in `INSTALLED_APPS`, so its templates win.
A failed delivery, for any reason, keeps the invitation and shows its link instead.
The invite page asks `POST auth/invitation/` for the bound address and locks the field.
`ithibati.address` changes an addressed account's address: `/account/address/` mails a link to the new one.
An account may ask `ITHIBATI["ADDRESS_REQUESTS_PER_DAY"]` times a day (default 5), counted in the cache.
Only the same account's press on `/account/address/confirm/` writes it; the old address gets a notice.
The page names the account's pending address; the confirmation checks the link's token in one locked query.
The link's token follows `#`; `passkeys.mjs` keeps it in `sessionStorage` through a sign-in.
The settings page links there for addressed accounts.
The task `prune_account_links` deletes expired invitations and address requests hourly.
`sikio.test_runner.Baker` gives every baked account the identifier `USERNAME_FIELD` names.
`tests.utils.addressed()` switches a test to addresses by patching `User.USERNAME_FIELD`.
`PICTURE_CACHE_DIR` holds downloaded artwork; in `DEBUG` it defaults to `cache/pictures`.
Outside `DEBUG` it has no default; `sikio.E003` refuses a missing or relative path.
Mount it as a volume, so a new image keeps the cache.

PostgreSQL is the only supported database, through psycopg 3.
`DATABASE_URL` defaults to `postgres:///<package>` over the local Unix socket.
`mise run manage createdb` creates that database.
`mise run bootstrap` calls it and then migrates.
Tests need a running PostgreSQL server and the CREATEDB privilege.
Django's connection pool is on; `DATABASE_POOL=false` turns it off for PgBouncer in transaction mode.
Each process holds 1 to 10 connections, set by `DATABASE_POOL_MIN_SIZE` and `DATABASE_POOL_MAX_SIZE`.
Under ASGI each concurrent sync view holds one, so the maximum caps concurrent requests per process.

`EMAIL_URL` configures email and defaults to `console:`.
`sikio/email_url.py` turns it into the `MAILERS` setting.
Django 6.1 deprecates the `EMAIL_*` settings, so settings.py sets none of them.
settings.py silences Django's deploy check `mail.E001`, which refuses `console:` outside `DEBUG`.
Only addressed accounts send mail, and `ithibati.E001` refuses a development backend for them.

The default cache is Django's `DatabaseCache` in the table `django_cache`.
`migrate` creates it through a pre_migrate receiver in `<package>/cache.py`.
The table exists before the first migration runs, so data migrations may use the cache.
The table is UNLOGGED: writes skip the WAL, and a crash empties it.
Standbys do not replicate UNLOGGED tables, so read replicas cannot serve the cache.
It holds up to 10000 entries; `CACHE_URL=db://django_cache?max_entries=N` changes that.

## Logging

structlog formats every record, through django-structlog and `sikio/log_config.py`.
`LOG_FORMAT` is `json` or `console`; the default is `console` in `DEBUG` and `json` otherwise.
`LOG_LEVEL` defaults to `INFO`.
JSON output is one object per line on stderr, with `request_id` and `user_id` bound per request.
Sikio writes no access log: request start, 2xx and 3xx log at `DEBUG`, 4xx at `WARNING`, 5xx at `ERROR`.
A request line holds only the method and the path, without query string, user agent or client address.
`log_config.request_without_query` applies the same to request objects from Django's own loggers.
A WebSub callback's token is a credential; `log_config.redact()` replaces it in request lines and messages.
A closed server-sent event stream cancels its response; `request_cancelled` logs at `DEBUG`.
Tasks log only failures; a task's records carry the `request_id` of the request that enqueued it.
That hand-over uses the second database cache, `django_structlog`.
Management commands keep their own log files under `logs/`.

## Frontend

Pages are rendered on the server.
htmx adds interactivity; there is no SPA framework.
htmx 4 and its hx-sse extension are vendored in `assets/vendor/htmx`.
`mise run update-htmx <version>` replaces them after checking the npm checksum.
Both load without `defer`, so htmx starts at `DOMContentLoaded`, after hx-sse registered.
Deferred, htmx starts in a timer that can run first, and `#live` then never connects.
hls.js is vendored in `assets/vendor/hls.js` with its license; `mise run update-hls <version>` replaces it likewise.
django-htmx provides `request.htmx` and, in `DEBUG`, shows error pages for failed htmx requests.
Do not use its `{% htmx_script %}` tag: it loads the htmx bundled with django-htmx.
htmx 4 passes attributes to descendants only with the `:inherited` suffix, as in `hx-boost:inherited`.
`assets/js/csrf.mjs` sets the `X-CSRFToken` header on every htmx request from the `csrftoken` cookie.
The cookie follows the token rotation in `login()`, which a token fixed in the page does not.
The script also removes the field `csrfmiddlewaretoken`, which Django prefers to the header.
Keep `CSRF_COOKIE_HTTPONLY` off, so the script can read the cookie.
Before the cookie exists, the script reads the token from `<meta name="csrf-token">` in `base.html`.

`SECURE_CSP` in `settings.py` sets the Content Security Policy through Django's middleware.
Templates carry no inline `<script>` and no `hx-on`, so `script-src` needs no `'unsafe-inline'`.
Each opening beyond `'self'` belongs to the player and has its reason written beside it.
`SECURE_REFERRER_POLICY` is `same-origin`, not `no-referrer`.
With `no-referrer`, Firefox and Safari send `Origin: null` on htmx requests, which fails the CSRF check.
Every page sets that cookie, which makes responses vary on `Cookie`.
htmx 4 swaps 4xx and 5xx responses, and requests time out after 60 seconds.
Tailwind CSS comes from django-tailwind-cli, which needs no Node.js.
daisyUI is off: `TAILWIND_CLI_USE_DAISY_UI` is `False`.
The source is `sikio/styles/app.css`, outside the static directories.
collectstatic cannot resolve its `@import "tailwindcss"`.
Its `url()` paths stay as written, so they are relative to the built `assets/css/tailwind.css`.
Colours are named by role, such as `bg-ground` and `text-muted`; dark mode redefines the same tokens.
IBM Plex Sans and Mono are self-hosted in `assets/fonts`, under the SIL Open Font License.

`base.html` enables `hx-boost` for the whole page.
Every boosted request swaps `<main id="page-content">`, which is also the `hx-history-elt`.
The value of `hx-boost` configures that swap; other htmx requests keep htmx's own target and swap.
A link or form with its own `hx-get` or `hx-post` is not boosted.
`#player-dock` sits beside it, outside the swap target, so navigation never moves the player.
Every page, error pages included, extends `base.html`.
A response without `#page-content` is loaded as a full page instead, by `assets/js/app.js`.

JavaScript is native ES modules; `assets/js/app.js` is the entry.
Development loads the modules one by one, without a build step.
`collectstatic` replaces `js/app.js` with one minified bundle of them, built by esbuild through `django-static-bundle`.
The binary comes from the package `esbuild-bin`, so the build needs no Node.js.
The dependency group `build` holds it; `dev` includes that group, and the Docker image drops it after `collectstatic`.
hls.js stays a file of its own, since `import()` loads it by a URL from the page.
`register(selector, {mount, unmount})` from `assets/js/behaviors.mjs` attaches code to elements.
It mounts new matches after every swap and unmounts elements that left the document.
The static storage rewrites `import` paths in other modules to hashed names, so modules import by relative path.

The project runs on ASGI, under granian: `runserver` in development, `runprodserver` in production.
Both commands come from `django-granian-asgi`, which stands before `django.contrib.staticfiles` in `INSTALLED_APPS`.
Write views as sync functions unless they wait, such as a server-sent event stream.
`mise run runserver` keeps the terminal on stdin, so `breakpoint()` stops in a view.
Pages served over WSGI render no `#live`, since the stream view refuses WSGI; `live.PositionMiddleware` decides.

Member pages extend `member.html` and fill its block `content`: a sidebar from `lg`, below it no bars.
`member.html` replaces the block `page` of `base.html`, which holds `content` for plain pages.
Library views pass `sidebar.sidebar(user, filters, counts)` as `sidebar`; it holds the links and their counts.
Elsewhere the context processor `sikio.context_processors.sidebar` supplies it lazily, with no link marked.
Below lg `/library/` is the home in place of the sidebar, with a search of every item and the account links.
The home renders `_sidebar.html` in its content, and `member.html` leaves the header's copy out, so the ids stay unique.
Its row of round buttons shows the wordmark of `_wordmark.html`, which the masthead shows from lg.
Every other page has a fixed round button back to its parent, through `member.html`'s block `back`.
It leads to `/library/`; a page below another overrides the block with `_back.html` and that page's URL.
A list leads to `/library/` and the detail to its list; both have their own button, since a row swaps the detail alone.
A list's dialogs and website move into its `…` menu; a floating button leads to `/add/`.
`#top-bar` reserves the row of round buttons; `--top-bar` is its height.
`assets/js/top_title.mjs` backs the row with `#top-title` once the page scrolls, and shows the `h1` once it passed under the row.
An item's head counts through `data-top-title`, whose value is the item's title, since the cue sticks below the head.
`data-top-icon` adds the source's icon in front of the title.
Below lg the detail's `…` menu is a round button and holds every action of its header.
ithibati's pages extend `account.html` through `ITHIBATI["BASE_TEMPLATE"]`.
It extends `member.html` for a signed-in account and `base.html` otherwise, such as for signing in.
`/account/settings/` saves the start page, the language and `play_on`; see `sikio.account`.
Each control posts itself on change, and the server saves the field `HX-Source` names.
`/add/` adds a source from a pasted link or a search; see `sikio.sources`. `?url=` looks a link up at once.
Discovery runs inside the request; the page keeps nothing on the server.
A term searches Apple Podcasts, YouTube's and PeerTube's channels and videos, the Mediathek and media.ccc.de at once, for at most five seconds.
Kinds that share a search function ask it once; `discovery.mediathek_search()` returns series and programmes.
A Mediathek series hit names the series feed, `!channel #topic,words` with 20 programmes.
media.ccc.de's API searches talks; `ccc_conference_search()` filters its list of conferences by title and acronym.
That list leaves out a conference without talks, so the search asks for a term such as `40c3` by its address.
A talk's row saves it through its page, which `discovery.item()` resolves.
Subscribing with every present item runs `discovery.fetch(whole=True)`: one page of `MEDIATHEK_WHOLE` programmes.
A programme's row saves it alone; its token carries the programme, since the search cannot find it again.
`discovery.mediathek_item()` turns it into an entry of its series without a fetch, a `preview`.
The row's answer replaces its form alone, through the partial `add_source.html#saved-row`.
A PeerTube hit names a channel's page, not its feed; its token carries `page`.
Subscribing then runs `discovery.peertube_page()`, which takes only a PeerTube feed on the page's host.
The page then stays as the feed's alias.
A hit counts as followed when its URL is a followed feed's URL or alias.
An alias of a gone feed counts for nothing, and the next feed stored with that URL takes it over.
`sources.KINDS` names each kind of hit with its labels, search and platform; the searches share one thread pool.
YouTube has no search without an API key; `discovery.youtube_channel_search()` reads its results page.
A platform switched off is not asked. `sikio.feeds.search_rank.score()` orders the hits of every source.
Radio buttons filter the hits by kind through CSS in app.css, without a request.
Each row carries a token signed by `django.core.signing` with its feed's URL, aliases and picture, valid for an hour.
`discovery.item()` resolves a link to one video or episode: YouTube, an Apple Podcasts episode or an episode page.
`discovery.item_in()` finds it among the feeds `discover()` already returned, so `/add/` fetches a link once.
A video its channel's feed no longer lists is built from oEmbed.
Its watch page adds the description, and a date if it states one.
A page's single Podigee player leads to its episode when no linked feed lists the page.
Its feed then comes first. A site's or a show's start page names no episode.
`Found.episode` carries the episode's id from `discover()` to `item_in()`.
A video's page on a host of `VIDEO_INDEX_HOSTS` in `discovery/website.py`, DjangoTV or PyVideo, leads to its YouTube video.
`Found.video_id` carries the id from `discover()` to `item_in()`; elsewhere an embedded video counts for nothing.
A link to one item offers it alone on `/add/`; `library.save()` stores its feed without a subscription and saves it.
It stores with `backfill`, so the feed's subscribers receive no item older than its newest.
media.ccc.de is the exception: its feed lists every talk, and talks are released in any order.
Subscribing fetches the feed again through it; the signature keeps a client from tying a link of its choice to a feed.
Every row opens the one dialog through an invoker command, `command="show-modal"`.
`assets/js/subscribe.mjs` gives the dialog the row's token and title from the `command` event's source.
`/subscriptions/` lists the account's subscriptions; see `sikio.subscriptions`.
Its search field sends `q` as one types and replaces `#subscription-rows` alone, through `subscriptions.html#rows`.
Its forms send the field's value through `hx-include`; the answer sets the address by `HX-Replace-Url`.
Editing and unsubscribing open the dialogs of the source's page, through `?dialog=`.
`library.refresh()` and `refresh_all()` claim feeds not checked within a minute and queue `refresh_feed`.
The task names the account that asked, whose pages load again when the check ends.
`refresh.explain()` puts a failed poll's reason in words, for this page and the sidebar.
`sikio.opml` reads and writes OPML; `/subscriptions.opml` exports, `/subscriptions/import/` imports.
An import file is read with its limits checked as it goes: 1 MB, 1000 nodes, depth 32, 50 sources.
The preview carries the sources in a signed token; the import runs as the task `import_opml`.
`library.import_sources()` fetches five feeds at a time; a known source gains its tags and keeps its settings.
The task sends its result to the account's pages out of band, a failure too; the page waits for it.
`sikio.transfer` moves a library between Sikio instances: `/library.json` exports, `/subscriptions/library/` imports.
The document names entries by feed URL and external id; their content comes from the feeds again.
`transfer.parse()` refuses the whole file for one invalid value; 5 MB, 500 subscriptions and 20000 entries at most.
The task `import_library` runs `transfer.restore()`; `tasks.importing()` keeps it to one import per account.
New subscriptions take their settings and no present entries; `playback.restore()` writes the states.
A state the account already uses stays, unless a subscription of the same import made it.
Preferences apply only while the account still has the defaults.
An entry its feed no longer lists comes back through its page with `discovery.item()`, if it was queued, in progress, starred or saved.
The library's URLs end in a slash; `sikio.paths.library_path()` builds them, and its converters read them.
Feeds, tags and items appear as their id and a title slug; reading takes the id only.
A list loads `sikio.rows.BATCH` rows at a time; `rows.py` adds the date headings of `date_groups.py`.
Sentinels at both ends request `?after=<id>` or `?before=<id>`, which renders the partial `library.html#rows`.
An item in the URL opens a window around it; the queue loads every row above it.
A row loads its item into `#item-detail` beside the list; the view then renders `item_detail.html` alone.
`sikio.detail.read()` prepares the detail; `sikio.notes.render()` sanitises show notes with nh3 at render time.
Images in notes load through the picture view; other images are dropped.
The detail's actions post the field `action` to the item's URL; the URL names the list as well.
`views._act()` answers with the next detail and sends the row, the count and the sidebar out of band.
Without htmx it redirects to the list.
The whole queue's rows carry a drag handle; `assets/js/queue_sort.mjs` moves the row and posts `action=move` with its index.
That answer is 204; after a refused move the page loads again through its boosted swap.
A filtered queue has no handles: its indexes would count only the rows it shows.
The search field sends `q` as one types and replaces `#list-scroll` alone, through `list_scroll.html`.
`sikio.head` builds the list head: status segments within a feed or tag, and the history's month calendar.
The calendar loads another month with `?month=YYYY-MM`; its days link to `?day=`.
The list head opens dialogs with `?dialog=<name>` into `#dialogs`; `sikio.dialogs` defines each one.
A dialog says where it opens, binds its form to the POST of `action=<name>`, and runs it.
Success answers with `HX-Location` through the boosted swap; an invalid form shows the dialog again.
Dialog templates extend `dialogs/base.html`; `assets/js/dialogs.mjs` opens them as modals.
`assets/js/reader_keys.mjs` maps the library's keys (j, k, m, s, f, ?) to the page's own links and buttons.
`assets/js/player_keys.mjs` maps the player's keys (p, arrows, Shift and arrows, u, x) on every page to the dock's player.
Without a player, p presses the detail's `#start-playback`. Both key maps skip events that `elsewhere()` names.
Every htmx request of a tab with a player sends `X-Playing-Entry`; Archive all spares that entry unless its checkbox says otherwise.
From lg a list without a selection loads its first row's detail and replaces the address; see `list.selectFirst`.
`_shortcuts.html` lists the keys; `assets/js/share.mjs` shares an item's original or copies it.
A `details[data-menu]` closes on a click outside, Escape or a choice inside, through `assets/js/menu.mjs`.
`library.place()` resolves a feed or tag list to a `Place`: its title, feed, subscription or tag.
Dialogs, the head's segments and the website link read the place, so they need no lookups of their own.
A subscribed feed's head opens its settings; `library.configure()` saves what `SubscriptionForm` reads.
An item that leaves the list gives way to its neighbour, through `HX-Push-Url`.
`assets/js/time_zone.mjs` stores the reader's IANA time zone in the `tz` cookie.
Views pass it to `Filters.read()`, which falls back to `TIME_ZONE` for a missing or unknown zone.

The template builtins include `i18n`, `static` and `lucide`, as in `{% lucide "play" size=16 %}`.
Templates use them without `{% load %}`.
`{# … #}` comments end on their line; a comment over several lines needs `{% comment %}`.

## Player

`sikio.playback` holds player sessions: `start()`, `save()`, `stop()` and `following()`.
One session owns an entry at a time; each start opens a new one.
`save()` refuses another session and a sample whose sequence is not above the stored one.
`Sample` refuses values outside the database bounds.
`sikio/player.py` serves the endpoints under `/player/`; each answers with `_player.html` for `#player-dock`.
`POST /player/progress/` answers 204, 409 for a stale session, 410 for a session a mark ended, 400 or 404.
`sendBeacon` cannot set headers, so the final sample sends the CSRF token as `csrfmiddlewaretoken`.
`GET /player/` rejoins after a reload: paused while the session still owns the entry.
`next` and `close` carry the player's last sample, so it cannot arrive after the session ended.
`assets/js/player.mjs` plays `#player`; `assets/js/reporter.mjs` sends its samples.
The dock renders the stored sequence and position; a newer beacon of the same session in `sessionStorage` wins.
A hidden page or `pagehide` saves by `sendBeacon`; other saves use `fetch`.
A conflict for a sample older than the last beacon is no takeover.
The entry and its session stay in `sessionStorage` until the dock closes.
The player follows Sikio's Elixir version: its face, its cue in the detail and its capsule.
`sikio.face.Face` prepares the audio face: times, chapter marks and the current chapter.
`_audio_face.html` renders it in the dock and as the detail's cue, so starting playback moves nothing.
The cue in `#player-slot` loads no media; `assets/js/audio_cue.mjs` starts the player at the chosen place.
A video's cue is its picture; `startEntry()` in `assets/js/player.mjs` starts or seeks either.
`sikio.player.Dock` prepares the dock: the link to the entry, artwork, embed and face.
`assets/js/audio_face.mjs` binds the dock's face; the chosen speed stays in `localStorage`.
`assets/js/media_session.mjs` announces the entry to the system's Media Session.
`assets/js/dock_place.mjs` sets `data-place` on `#player`; app.css places it by that attribute.
`pinned`: the detail shows the playing entry, and the player lies over its `#player-slot` by anchor positioning.
A pinned player sticks to the detail column's top from lg, and below the round buttons on a phone.
`compact`: from lg elsewhere, a window at the bottom left; sidebar and list pad their end for it.
`floating`: below lg elsewhere, the capsule at the bottom with a progress line; the add button floats above it.
The cue sticks like a pinned player, so neither moves when playback starts.
The detail's chapters play their entry from their start; `assets/js/chapters.mjs` marks the one at the position.
The player never moves in the DOM, since a moved iframe loads again.
`sikio.live.playback()` tells the account's docks of each `start()` and of a `mark()` that ends a session.
`follow()` in `assets/js/player.mjs` decides: another session interrupts the dock at once.
A mark by hand ends the session, and the dock posts to `/player/next/` without a sample.
The dock ignores its own session and any state older than its `data-updated`.
`/player/next/` then starts the next entry after heard or archived, and empties the dock after new.
A save that arrives before the event gets 410, and the dock moves on through `/player/next/` as well.
After each `library-changed`, its own tab's too, the dock asks `GET /player/check/` whether its entry is still in the library.
The answer is 204, or the dock with the notice that replaces the player; `playback.reachable()` decides.
It covers every way an entry leaves: an unsubscribe, a removal, a deletion in the admin.
A PeerTube, Mediathek or media.ccc.de entry plays in a `<video>` above the audio face; `Entry.native_video` names them.
A Mediathek or media.ccc.de entry plays its `media_url`; for PeerTube, `player.stream()` requests the instance's API on every dock render.
`discovery.peertube_stream()` returns the HLS playlist, else the tallest file up to 1080p or the smallest taller one.
It stores nothing. A start requests it before `playback.start()`, so an unreachable instance starts no session.
The dock then shows a notice instead of the player.
`assets/js/video.mjs` sets the source: a film or Safari's HLS directly, other HLS through hls.js.
hls.js loads on first use by `import()`, without a worker, and caps its levels at 1080p.
Native controls show in full screen only; `player_keys.mjs` then leaves the keys to them.
A media.ccc.de talk's files come from the API on every dock render, through `discovery.ccc_stream()`.
The feed names a translation for some talks; the API names the original, which plays with the MP3 file of its language.
Without an answer the stored file plays, without the sound button.
`SoundSwitch` in `video.mjs` acts as the dock's media element and switches to the audio-only file and back.
It carries position, rate, mute and play state.
iOS keeps audio, not video, playing in the background.
`discovery.peertube_stream()` takes that file from the API, else the entry's `audio_url` that `player.stream()` passes.
The detail's cue shows the button by `audio_url` alone, so the dock may add it when only the API names a file.
`assets/js/peertube_views.mjs` reports views at most every 10 seconds while playing.
The reports carry no credentials and no referrer.
Browser tests play VP9 files from `tests/fixtures/video`, since Playwright's Chromium has no H.264.
A YouTube entry plays in the youtube-nocookie embed, with `origin` from `SITE_URL`.
`assets/js/youtube.mjs` wraps the IFrame API in `YouTubeMedia`, which acts like a media element.
An embed whose `origin` differs from the page plays but never calls `onReady`, so no progress is saved.
`connect()` then shows the `SITE_URL` notice after `READY_TIMEOUT`.
The embed keeps YouTube's controls and Media Session.
Browser tests answer the IFrame API with a stub through `page.route`, so no request reaches YouTube.
Browser tests play a silent WAV file written at run time.
Their static handler answers byte ranges, which Chromium needs to seek.

## Accounts

Accounts sign in with passkeys only, through django-ithibati; every password is unusable.
ithibati's `passkeys.mjs` reads no cookie and no meta tag.
It takes the CSRF header and token from the element that `{% csrf_attributes %}` marks.
The tag follows `CSRF_HEADER_NAME` and works with `CSRF_USE_SESSIONS`.
`manage.py claim` prints an invitation for the first account, which becomes a superuser.
Later accounts join by invitation; the admin adds none, since such an account would have no passkey.
Administrators are active superusers with `is_staff`; `User.clean()` keeps the last one.
`sikio.apps.AdminConfig` replaces `django.contrib.admin` in `INSTALLED_APPS`.
Its admin site extends ithibati's, which signs in with a passkey and needs a passkey confirmation.
Each admin request renews it; five idle minutes end it.
A passkey sign-in counts as that confirmation; a recovery code sign-in does not.
`AdminConfig` follows `sikio` in `INSTALLED_APPS`, so the templates in `sikio/templates/admin/` win.
`base_site.html` there loads `assets/css/admin.css`, which sets the admin's colour variables to the palette of `app.css`; change both together.
`tests/test_browser_admin.py` compares them.
`sikio/admin_site.py` sets the admin's name and groups its models by task in `GROUPS`.
Add a new admin model there; without a group it appears under More.
`app_list.html` is Django's template without links in the group headings; compare it after a Django upgrade.
`index.html` hides the start page's heading, which would repeat the header.
The user page has no password: `sikio/admin.py` drops the field and answers its form with 404.
Each model field has a translated `verbose_name`; `tests/test_admin.py` checks the models of the admin.
Models whose rows Sikio creates itself extend `SikioCreates`, which offers no Add.
Views that change an account's security use `ithibati.confirmation.confirmation_required`.
Tests sign an administrator in with `tests.utils.sign_in_as_admin`, which adds that confirmation.

## Product site

`docs/` is the source of the product site, which Zensical builds with `zensical.toml`.
`.github/workflows/pages.yml` publishes it on GitHub Pages at `https://sikio.someonewho.codes`.
`docs/index.md` renders `site-theme/home.html`, the landing page; the texts are in that template.
`site-theme/main.html` gives every page its Open Graph tags, with `docs/assets/shots/card.png` as the picture.
`docs/assets/js/page-player.js` shows its scroll position as a player with the sections as chapters.
`docs/assets/css/site.css` repeats the palette of `app.css`; change both together.
The site sends no request to another host: fonts are local, and `partials/source.html` drops the star count.
`tests/screenshots.py` takes the pictures from invented sources; no publisher's artwork goes on the site.
After a visible change of the interface, run `mise run screenshots` and commit `docs/assets/shots`.
A list in `docs/` needs a blank line above it, and nested content four spaces.

## Browser extension

`sikio.api` serves the browser extension under `/api/v1/`; sikio-extension is its client.
Its paths, parameters and JSON shapes are a contract: they end without a slash and keep sikio-elixir's names.
`sikio.extensions` connects an extension with an authorization code and PKCE (RFC 7636, S256).
The extension opens `/extension/connect` with `redirect_uri`, `state`, `code_challenge` and `client`.
Only `SITE_URL` + `/extension/connected` and Firefox's `extensions.allizom.org` and Chrome's `chromiumapp.org` redirect URIs pass.
`/extension/connected` serves an extension that connects through a tab; the code and state follow `#` there.
Connecting needs a recent confirmation, or a sign-in through the page's link within ten minutes of its click.
`/extension/sign-in/` remembers the click; a `user_logged_in` receiver confirms the session that signs in.
That confirmation counts for connecting only, and a sign-in on another device confirms nothing.
The answer leaves through `HX-Redirect`, since `form-action 'self'` blocks a form's redirect to another origin.
`POST /api/v1/token` exchanges the code and its verifier for a token; a code serves one attempt within a minute.
The database holds digests of codes and tokens only.
`api.extension_api` admits a bearer token alone, never a session; it answers 401 with `invalid_token` otherwise.
`docs/api.md` documents the endpoints: subscriptions, match, lookup, items and pictures.
`lookup`, subscribing and adding run discovery inside `http.deadline(api.DEADLINE)`, 30 seconds for every fetch together.
`/account/extensions/` lists the connected extensions and disconnects them.
The task `prune_extension_grants` deletes expired codes hourly.

## Translations

Code that runs at import translates lazily: models, forms and module constants import `gettext_lazy as _`.
Code that runs per request translates at once: views import `gettext as _`.
A lazy string is a proxy, not a `str`; pass `str(text)` to code outside Django, such as `json.dumps`.
Forms therefore live in `forms.py`, apart from the views.

The page speaks the browser's language: English, or German through `LocaleMiddleware`.
An account that chose a language in its settings, `User.locale`, gets that one; see `sikio.account.AccountLocaleMiddleware`.
`sikio/locale` holds the German catalogue; django-ithibati brings its own.
The overrides in `sikio/templates/ithibati/` put ithibati's texts into Sikio's catalogue as well.
After adding or changing a text, run `mise run messages` and translate the new entries.
`tests/test_translations.py` refuses a text missing from a catalogue, an empty translation and a fuzzy one.
The German texts use the app's terms: Eintrag, Bibliothek, Verlauf, Abo, Favoriten, Queue, Inbox.
`mise run test` and `mise run test-browser` compile the catalogues first; git ignores the `.mo` files.

## Management commands

Write commands as django-click functions with `@command()` from `<package>/management/base.py`.
`@command()` adds a rotating log file in `logs/`, the system checks and `--skip-checks`.
`@pass_logger` passes the command's logger in as `logger`.

```python
import djclick as click

from <package>.management.base import command, pass_logger


@command()
@click.argument("source")
@pass_logger
def main(logger, source):
    logger.info("importing from %s", source)
```

## Tasks

Tasks use Django's tasks framework, `django.tasks`.
Define them in `<package>/tasks.py` with `@task`.
The default backend, `django_tasks_db.DatabaseBackend`, stores tasks for `mise run worker`.
`TASKS_BACKEND=django.tasks.backends.immediate.ImmediateBackend` runs a task inside `enqueue()`.

django-periodic-tasks schedules recurring tasks with cron expressions.
The schedules are rows of its `ScheduledTask` model, edited in the admin.
`mise run worker` runs a scheduler thread that enqueues each schedule when it is due.
The scheduler checks every 15 seconds; `PERIODIC_TASKS_SCHEDULER_INTERVAL` changes that.
`<package>/schedules.py` lists the default schedules, in `TIME_ZONE`.
`migrate` creates each one whose task has no schedule.
A deleted default schedule returns with the next `migrate`. Disable it instead.
`prune_task_results` deletes finished results older than 14 days at 03:00.

`django.tasks` has no retries.
A worker killed during a task leaves its row `RUNNING`.
`fail_stale_tasks` runs every 15 minutes.
It marks a row `FAILED` with `StaleTaskError` after `TASKS_STALE_AFTER_MINUTES`, default 60.
A task still alive at that point overwrites `FAILED` when it ends.
Keep the limit above the runtime of the longest task.
Keep tasks short and idempotent.
Split long work into several tasks.

Every worker runs a scheduler.
Row locks with `SKIP LOCKED` keep two workers from enqueueing one schedule twice.

## Live updates

[django-pg-sse](https://github.com/oliverandrich/django-pg-sse) pushes server-sent events over PostgreSQL LISTEN/NOTIFY.
[Its docs](https://django-pg-sse.readthedocs.io/) cover the API, the [settings](https://django-pg-sse.readthedocs.io/en/latest/settings.html) and [deployment](https://django-pg-sse.readthedocs.io/en/latest/deployment.html).
This section covers the project's wiring.

Every page of a signed-in account opens one stream on `user:<pk>` in `#live`, beside the dock in `base.html`.
`{% sse_attrs user=True since=live_since %}` renders it; the first connect replays the events after that position.
`live.PositionMiddleware` reads the position of a page load before the view, so an event during the view is not lost.
Only a page load gets `#live`: over ASGI, signed in, without htmx; a boosted swap leaves it in place.
It lies outside `#page-content`, so navigation keeps it open.
`sikio/live.py` sends the project's events; `assets/js/live.mjs` passes named events to their handlers.
`live.progressed()` sends a row's bar and time left, `#progress-<pk>` and `#left-<pk>`, out of band.
`live.counts()` sends every count of the sidebar out of band; a count of zero stays in the page, hidden.
Their markup does not depend on the page's filters, so one message fits every page.
`sikio.playback` sends the progress when the row would show it differently, about once a minute while playing.
It calls `live.changed()` when an entry's status or queue rank changed, and on every queue change.
`live.changed()` sends the counts and the event `library-changed`.
Modules that `sikio.live` imports, such as `library` and `store`, send the signal `sikio.signals.library_changed` instead.
Receivers in `sikio/receivers.py` call it for subscriptions, tags, saved and starred entries, the admin included.
`store.deliver()` tells every account that received new entries; `store.remove_entries()` every account that held them.
`assets/js/live.mjs` loads a page marked `data-live-reload` again on `library-changed`, swapping `#page-content` with `outerMorph`.
The first change reloads at once; changes within the next second reload once after it.
An open dialog or a focused field in `#page-content` holds the reload until it closes or loses the focus.
An answer that arrives meanwhile is dropped, and the page reloads afterwards.
One transaction tells each account once, however many receivers call `live.changed()`.
The reload sends `X-Live-Reload`; an item that left the library then gives way to its list, through `HX-Replace-Url`.
Every htmx request from `#page-content` sends the tab's id as `X-Tab`, since its answer updates the page itself.
`live.TabMiddleware` puts it into the event, and that tab ignores it.

`broadcast(topic, data)` sends after the current transaction commits; a rollback sends nothing.
`broadcast(..., immediate=True)` sends at once, even if the transaction rolls back.
It needs `PG_SSE["IMMEDIATE_DATABASE"]`; see [Sending now](https://django-pg-sse.readthedocs.io/en/latest/sending-now.html).
Render HTML from a template partial, such as `render_to_string("chat.html#message", context)`.
A page opens one stream for all its topics: `{% sse_attrs "a" "b" %}`, from `{% load pg_sse %}`.
The tag adds the position the page rendered at, so the first connect replays what came after it.
`{% sse_scripts %}` in `base.html` retries a first connect that failed, such as during an update.
htmx swaps each message; elements with `hx-swap-oob` or `<hx-partial>` update the page anywhere.

```python
def room(request, pk):
    messages = list(Message.objects.filter(room=pk))
    return render(request, "room.html", {"messages": messages, "topic": f"room:{pk}"})
```

```html
<ul id="messages"></ul>
<div {% sse_attrs topic %}></div>
```

```python
from django_pg_sse import broadcast

html = '<ul id="messages" hx-swap-oob="beforeend"><li id="message-7">Hi</li></ul>'
broadcast(f"room:{room.pk}", html)
```

`broadcast_json(topic, value, event="name")` sends JSON in a named event for client code.
htmx dispatches it as a DOM event on the stream element; `event.detail.data` holds the JSON.
Event names starting with `pg-sse:` are reserved for the package; `broadcast()` refuses them.

`can_subscribe()` in `<package>/events.py` decides who may read a topic.
`public:…` is open to everyone, `user:<id>` to that user; every other kind stays closed.
Add a case for each new kind of topic, such as chat rooms with a membership check.
A refused topic gets a 403 with an empty body.
In `DEBUG`, django-htmx replaces the page with that error response, so the page turns blank.
It runs when a stream opens, so taking access away needs `close_streams(user=...)` or `close_streams(session=...)`.
Each closed stream receives an event named `closed`, and htmx reconnects through the check again.
Add `hx-sse:close="closed"` to a stream element that should stop instead.
Logging out closes the streams of that session.
Signing out on all devices closes every stream of the account and disconnects its extensions.
A receiver of `ithibati.signals.signed_out_everywhere` in `sikio/receivers.py` does both.
Call `close_streams(user=...)` after a password change, so other sessions lose their streams.
Logging in as another user without logging out first closes nothing: Django drops the old session key without a signal.

Every event is stored, so a reconnecting browser receives the events it missed.
`EVENTS_RETENTION_HOURS` (default 24) sets how far back that reaches.
The task `prune_stream_events` in `<package>/tasks.py` deletes older events hourly.
A page can show an element before its stream delivers the same event, such as after the hub reconnects.
htmx 4 appends with `beforeend` without comparing ids, so guard the target:
`hx-swap-oob='beforeend target:"#messages:not(:has(> #message-7))"'`.
Each granian worker holds up to 2 + `PG_SSE["STREAM_CONNECTIONS"]` (default 4) connections for the streams.
They come on top of Django's pool.

## Feeds

`sikio/feeds/` fetches, parses and stores feeds.
Every outgoing request goes through `sikio.feeds.http`, never through httpx2 directly.
Its `PublicBackend` resolves each host where it connects and refuses it unless every address is public.
Only ports 80 and 443 pass; TLS verifies the host name.
`http.get()` follows up to four redirects and checks each one like the first URL.
It accepts gzip and refuses other encodings; the cap of 8 MB by default counts decompressed bytes.
`http.deadline(seconds)` bounds every fetch inside its block together; `http.in_context()` carries it into a pool's thread.
`sikio.feeds.parser` reads podcast RSS, PeerTube RSS, MediathekViewWeb RSS, DjangoTV RSS, media.ccc.de RSS and YouTube Atom; it refuses any document with `DOCTYPE` or `ENTITY`.
It parses with expat without namespace processing, so elements keep prefixes such as `itunes:image`.
Some feeds use a prefix without declaring it, which a namespace-aware parser refuses.
A `<generator>` starting with PeerTube marks a PeerTube feed, which also declares the podcast namespace.
Without one, an audio item marks a podcast, and a video item with `media:embed` marks PeerTube.
A PeerTube entry has `embed_url` and the audio-only `audio_url`, but no `media_url`.
Its video renditions are HLS fragments, which a browser cannot play as files.
A feed at `https://mediathekviewweb.de/feed` is a Mediathek search, marked by its address.
Its entries drop variants such as sign language and trailers, and keep one copy per page and title.
A copy without geo-blocking replaces a blocked one.
An entry's id joins its page and title, since MediathekViewWeb's guid changes between fetches.
`refresh.poll()` asks such a feed at `MEDIATHEK_URL` and parses the answer under the public address.
A feed at `https://media.ccc.de/c/<conference>/podcast/mp4-hq.xml` is a conference, marked by its address.
Links to its page, its other video formats and its talks lead to that feed; its audio feeds stay podcasts.
A folder's page, `/b/…`, leads to its conference if it links exactly one.
A description with known tags counts as HTML; its plain line breaks become `<br>`.
A talk's id is its `dc:identifier`, since the guid names the file and its upload time.
A conference without talks and an unknown one get the same answer; `refresh.answered()` asks the API which it is.
`sikio.feeds.store.store()` upserts a parsed feed and its entries in one transaction.
A feed at `https://djangotv.com/…/feed/` is a DjangoTV channel, marked by its address; `/feeds/` lists 10 items of all channels and is refused.
Its items name the YouTube video and its length in `media:content`; an item without a YouTube video is left out.
A DjangoTV feed holds 20 items, while an import can bring more.
When a full feed brings a new item, `store()` notes a search in `Feed.overflow_after` and `overflow_at`.
The task `read_overflow` then runs `overflow.search()`, which reads the feeds of every year since the oldest item and of every year the items' pages name.
Every poll repeats an open search while a year's feed fails, for seven days after the last import; a 404 is no failure.
A subscription made after `overflow_at` archives the items the search finds.
A queue holds the items of one import in order of their date.
A poll replaces title, media, audio and embed URLs, video id and date (`store.REPLACED`).
An empty value leaves any other stored field as it is.
It writes only entries whose values changed, and never clears the Shorts flag.
With `backfill`, such as a longer page of a series, subscribers receive only entries newer than the newest stored.
A `preview`, built without a fetch, backfills too and leaves a known feed's title, validators and schedule.
New entries reach subscriptions with `queue` or `skip` delivery in the same transaction.
`store.lock_queue()` locks the account row; take it before computing a queue rank.
Every entry an account sees has a `PlaybackState`; `library.tally()` counts unfinished entries from these states alone.
`deliver()` and `subscribe()` give new entries one, and `configure()` gives Shorts one when a subscription shows them.
A receiver in `sikio/receivers.py` gives saved and starred entries one, whatever path adds them.
`unsubscribe()` drops untouched states. Tests that create entries with baker call `tests.utils.give_states()`.
`sikio.feeds.refresh.refresh()` fetches a stored feed with a conditional GET.
A failure sets `last_error` and retries after `FEED_POLL_MINUTES`, or later when the server asks.
The task `claim_due_feeds` runs every five minutes and claims due feeds with `SKIP LOCKED`.
It sets `refresh_claimed_at` and enqueues one `refresh_feed` task per feed.
`refresh_feed` releases the claim; a claim older than an hour counts as lost.
Tasks are never retried; the feed's `next_check_at` is the schedule.
`sikio.feeds.discovery` turns a pasted link or a search term into feeds; it raises `DiscoveryError`.
The package has one module per platform; `website.py` reads any other page, and `base.py` holds the shared types.
The rest of `sikio/` uses only the names in the `__all__` of `discovery/__init__.py`.
It reads feed URLs, links in web pages, YouTube channels, handles and videos, and Apple Podcasts links.
A page that is no feed is asked for NodeInfo before link discovery: a PeerTube video page links its comment feed.
Only NodeInfo 2.0 on the same host counts.
PeerTube links lead through the instance API to a channel, account or instance feed.
`discovery.item()` names a PeerTube video by `origin/w/<shortUUID>`, as its feed does.
A video the feed no longer lists is built from the API.
Requests for YouTube pages carry `Cookie: SOCS=CAI`; without it, YouTube sends a consent page in the EU.
`store()` enqueues `fetch_artwork` for a podcast without artwork, which asks Apple's directory.
It first claims the feed through `artwork_claimed_at`, so a pending task is not enqueued twice.
After an unreachable directory the claim stays; the first store after an hour asks again.
`manage.py subscribe <username> <url>` subscribes an account through discovery and `store()`; `--pick` chooses among several feeds.
`sikio.library.subscribe()` holds the rules: the platform switch, then `store()`, then the subscription.
A new subscription receives the newest present entry by default and archives the others; `--existing` changes that.
`manage.py refresh <feed>` refreshes one feed now, named by its id, its URL or an alias.
Administrators remove shared content in the admin: deleting a feed cascades to every library.
Deleting an entry goes through `store.remove_entries()`, which also blocks it in its feed.
`store()` skips blocked entries; deleting the `BlockedEntry` lets a refresh add the entry again.
`sikio.feeds.hub` subscribes followed YouTube channel feeds at Google's WebSub hub; other feeds keep polling.
The task `sync_hub` runs hourly: it asks the hub for new and due subscriptions and drops unfollowed ones.
The hub verifies at `GET /websub/<token>` and pushes signed `POST`s there; a push only brings the next check forward.
A push during a running refresh leaves the feed due, through `HubSubscription.announced_at`.
A feed whose hub announces videos is checked once a day; while an announced video is missing, at the base interval.
`http.post()` sends a form or JSON with the same address checks as `get()` and follows no redirect.
`sikio.feeds.chapters.load()` fetches a chapters file on first use and keeps the result on the entry.
The detail renders without a pending file; `#item-reading` then loads it with `?part=reading`.
A failed fetch is not kept; the cache holds the next attempt back for an hour.
`sikio.feeds.descriptions.load()` reads a YouTube entry's missing description and date from its watch page the same way.
`chapters.of()` returns an entry's chapters and its notes; without two explicit chapters it reads timestamps from the notes.
`sikio.pictures` fetches publisher pictures and caches them in `PICTURE_CACHE_DIR`; pages never load them directly.
A page links a picture through `pictures.url(candidates)`, a signed reference served by `/pictures/<reference>`.
Only signed references are fetched, so the view is no open proxy; the fallback is a static file name.
Only JPEG, PNG, GIF and WebP are cached, detected from their bytes; an SVG could carry script.
A failed candidate is retried after a day, or after ten minutes when the failure was transient.
A candidate `page <url>` is the preview picture a page names; `icon <site>` is a website's icon.
Either is cached under the candidate, so a cached picture needs no request to its page.
A Mediathek programme without a picture tries its broadcaster's page, then the broadcaster's icon.
A series has no icon; `sikio.feeds.broadcasters` names the broadcaster's site by the feed URL's channel.
At most `pictures.PAGE_SLOTS` pages are read at once per process, each within five seconds.
A request waits up to `PAGE_WAIT` seconds for a slot, then shows the fallback without a failure marker.
The task `prune_pictures` deletes pictures not served for 30 days, daily at 03:17.
The `httpx2` logger stays at `WARNING`: its request lines carry URLs, and private feed URLs may hold tokens.

## Tests

Tests use Django's test framework with django-test-plus and model-bakery.
The test runner in `<package>/test_runner.py` adds rich output.
It also swaps the manifest static storage for a plain one, so tests need no `collectstatic`.
It sets the default task backend to `ImmediateBackend`, so enqueued tasks run inside the test.
Write a failing test before a fix or a feature.
No feed request reaches the network: the runner answers each one with an `AssertionError`.
`tests.utils.feed_server(handler)` answers them instead, with `httpx2.Request` in and `httpx2.Response` out.

JavaScript modules have tests beside them in `assets/js/*.test.mjs`, run by node's own test runner.
They use no npm packages; a test that needs `document` sets a minimal stand-in on `globalThis`.
mise pins node; `mise run test` runs the Python suite, then the JavaScript tests.
Changes to templates, CSS and JavaScript are also checked in a browser, with computed values.
Browser tests carry `@tag("browser")` and run against `StaticLiveServerTestCase` in Chromium.
Its server runs the project over ASGI in granian's embedded server, `tests/asgi_server.py`.
Django's own live server speaks WSGI, which cannot stream server-sent events.
htmx reports a stream as connected before the server subscribes it; `wait_for_stream()` sends probe events until one arrives.
`tearDown()` waits until the server answers no request, so a beacon of the closed page cannot meet the flush.
Playwright's `networkidle` never comes with an open stream; `settle()` waits for the other requests instead.
`mise run test` leaves them out; `mise run test-browser` runs them, and CI runs both.
Browser tests subclass `tests.browser.BrowserTestCase`, which opens one page per test.
They load the single modules; `tests/test_browser_bundle.py` runs against the collected files with the bundle.
Chromium's virtual authenticator holds passkeys from `ithibati.testing.enrol`.
Install the browser once with `uv run python -m playwright install chromium`.
A bare `playwright` may resolve to the npm package through mise's node.

## Production

The Docker image runs `manage.py runprodserver`, granian over ASGI on port 8000, and migrates on start.
Before that it runs `check --deploy`, which stops the start on errors but not on warnings.
Deployments run behind Caddy, which terminates TLS and compresses pages.
Outside `DEBUG` Sikio trusts `X-Forwarded-Proto` (`SECURE_PROXY_SSL_HEADER`), so the proxy must be the only way in.
Without it, the CSRF check refuses every POST from the browser's https origin.
Cookies are `Secure` and plain HTTP redirects to HTTPS; `SECURE_HSTS_SECONDS` (default 0) is the operator's choice.
`docs/compose.yaml` runs web, worker and PostgreSQL; `docs/compose.caddy-docker-proxy.yaml` joins shared networks.
`docs/compose.tailscale.yaml` puts a Tailscale container in front instead of Caddy; see `docs/install/tailscale.md`.
Each example names the latest released `X.Y`; `tests/test_compose_examples.py` compares it with `CHANGELOG.md`.
CI starts `docs/compose.yaml` with the built image and checks health, the sign-in page, `claim` and the worker.
A version tag such as `v0.10.0` publishes the image to `ghcr.io/oliverandrich/sikio` for amd64 and arm64.
The version comes from the git tag through hatch-vcs; `sikio.__version__` reads it from the package metadata.
The image's build context holds no `.git`, so `release.yml` passes the version as the build argument `VERSION`.
Without a tag, such as in CI, the version is `0.0.0`.
It is tagged `0.10.0`, `0.10` and `latest`; a pre-release tag such as `v0.11.0-rc.1` only as itself.
After the image, `release.yml` creates the GitHub release with the tag's section of `CHANGELOG.md`.
`mise run release-notes <tag>` prints those notes; relative links point at the tag's files.
A tag without a section fails before the build; a pre-release falls back to `[Unreleased]`.
The build skips the system checks, since they need runtime settings such as `SITE_URL`.
The test runner sets a picture directory and no HTTPS redirect, so the suite runs without `.env` as in CI.
Outside `DEBUG`, servestatic serves `STATIC_ROOT` and `MEDIA_ROOT` in front of Django, through `wrap()` of `django-static-bundle` in `<package>/asgi.py`.
`collectstatic` keeps only files with a content hash in their name, plus the manifest.
It writes `.br`, `.gz` and `.zstd` copies of each, and servestatic sends the smallest one the browser accepts.
The storage comes from `django-static-bundle`; it bundles `js/app.js` and rewrites `import` paths in `.mjs` modules.
Hashed static files get an immutable ten-year cache.
Media gets an `ETag` and `Cache-Control: no-cache`, so browsers revalidate.
Media skips Django's middleware, so `wrap()` adds `nosniff` and a sandboxing CSP itself.
Media responses carry no `Access-Control-Allow-Origin`, so other origins cannot read them through `fetch`.
servestatic serves nothing outside `MEDIA_ROOT`.
A `STATIC_URL` or `MEDIA_URL` with a host, such as an S3 bucket, turns that part off.
The image keeps uploads in the volume `/data`, at `/data/media` through `MEDIA_ROOT`.
Reference static files only through `{% static %}`; a hard-coded `/static/...` path gets a 404.
In `DEBUG`, Django serves static files from the app directories without `collectstatic`.
Under `mise run runserver` they carry `Cache-Control: no-cache`.
A browser then fetches a rebuilt `tailwind.css` at once.
`runserver` without `--nostatic` serves them through Django's own handler, without that header.
`GRANIAN_*` environment variables configure granian, such as `GRANIAN_WORKERS`.
granian waits for open responses when it stops, and a server-sent event stream stays open.
`runprodserver` therefore kills a worker that has not stopped after 5 seconds.
`GRANIAN_WORKERS_KILL_TIMEOUT` overrides that.
`GRANIAN_BACKPRESSURE` limits the requests per worker that wait for Python. Open streams do not count.
granian's default is its backlog of 1024 divided by the workers.
While the queue is full, a new request waits for one second, then granian answers 503.
The argument `worker` starts the task worker from the same image.
Only the web process migrates, so start the worker after it.
On the first SIGTERM the worker finishes its current task, then exits.
Docker sends SIGKILL after 10 seconds, which leaves a longer task `RUNNING`.
The worker's `stop_grace_period` in the compose files is 60 seconds; a large library import can take longer.
`SECRET_KEY` and `ALLOWED_HOSTS` must be set outside `DEBUG`.
`sikio/checks.py` reports them as `settings.E001` and `settings.E002`.
`settings.E001` stops every command that runs the system checks, the worker included.
`settings.E002` is a deploy check, so it stops `check --deploy` and with it the web start.
A process started without the entrypoint skips `check --deploy` and these deploy checks.

`GET /health` answers `{"status": "ok"}` without touching the database.
`GET /health/ready` also checks the database and the cache, and answers 503 when one fails.
`sikio/health.py` answers both before host validation, the HTTPS redirect, sessions and CSRF.
A health check on the loopback therefore passes without an entry in `ALLOWED_HOSTS`.
The image sets no `HEALTHCHECK`, because the worker serves no HTTP.
Set it on the web container only, for example:
`python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health')"`.
