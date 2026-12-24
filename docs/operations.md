# Operations

This is the reference for running Sikio: settings, processes, logs, accounts, updates and limits.
To install it, follow [Run Sikio with Docker](install/docker.md) or [Run Sikio on a tailnet](install/tailscale.md).

## Processes

Sikio needs PostgreSQL 15 or later and is tested with 18.
Every role that can connect to Sikio's database can send `NOTIFY` there.
A forged `NOTIFY` delivers no live update, but it costs each web worker a query.
On a shared server, grant `CONNECT` to Sikio's role alone:

```sql
REVOKE CONNECT ON DATABASE sikio FROM PUBLIC;
GRANT CONNECT ON DATABASE sikio TO sikio;
```

Sikio runs two processes from one image:

| Process | Command | Role |
| --- | --- | --- |
| `web` | `web` | Runs `check --deploy`, migrates, then serves through granian on port 8000 |
| `worker` | `worker` | Runs queued tasks, such as feed refreshes, imports and artwork lookups, and queues recurring tasks |

Only `web` migrates, so start the worker after it.
On `SIGTERM` the worker finishes its current task; the compose files give it 60 seconds.
A longer task, such as a large library import, is killed and later marked failed.
Any other command runs as given, such as `python manage.py claim`.

The recurring tasks are rows under **System**, **Scheduled tasks** in the admin, with a cron expression each.
An administrator may change or disable them there.
`migrate` creates each default schedule whose task has none, so a deleted one returns.
Disable a schedule instead of deleting it.
A `claim_due_feeds` slower than every five minutes delays the checks beyond `FEED_POLL_MINUTES`.

## Settings

Sikio reads its settings from environment variables.
Every process stops without `SECRET_KEY` (`settings.E001`).
`check --deploy` stops `web` without `ALLOWED_HOSTS` (`settings.E002`).
It also stops `web` for a wrong `SITE_URL`, `FEED_POLL_MINUTES`, `PICTURE_CACHE_DIR`, `SOURCE_URL`, `PEERTUBE_SEARCH_URL`, `MEDIATHEK_URL` or `ACCOUNT_IDENTITY`.
In email mode it stops `web` without mail settings.
A value of the wrong type, such as a word for a number, stops every process as the settings load.

| Variable | Default | Meaning |
| --- | --- | --- |
| `SECRET_KEY` | none | Signs sessions and links; required; changing it signs everyone out |
| `SITE_URL` | none | The public origin, such as `https://sikio.example.org`; passkeys are bound to its host; required, with https |
| `ALLOWED_HOSTS` | none | The host names Sikio answers, comma-separated, usually the host of `SITE_URL`; required |
| `DATABASE_URL` | `postgres:///sikio` | `postgres://USER:PASSWORD@HOST/DATABASE`; a password with symbols must be URL-encoded |
| `DATABASE_POOL` | `true` | `false` for PgBouncer in transaction mode |
| `DATABASE_POOL_MIN_SIZE`, `DATABASE_POOL_MAX_SIZE` | `1`, `10` | Database connections per process; the maximum caps concurrent requests |
| `PICTURE_CACHE_DIR` | `/data/pictures` in the image | Absolute path for cached pictures; mount a volume there |
| `MEDIA_ROOT` | `/data/media` in the image, else `media` | Directory for uploads, relative to the project unless absolute |
| `ACCOUNT_IDENTITY` | `username` | `username` or `email`; see [Naming or addressing accounts](#naming-or-addressing-accounts) |
| `EMAIL_URL` | `console:` | The mail server, such as `smtp://USER:PASSWORD@mail.example.org:587/?tls=True` |
| `DEFAULT_FROM_EMAIL` | the URL's `?_default_from_email=`, else `webmaster@localhost` | The sender of invitations and address confirmations |
| `WEBSUB` | `true` | `false` to subscribe no YouTube channel at Google's hub; see [WebSub](#youtube-channels-by-websub) |
| `FEED_POLL_MINUTES` | `60` | The shortest interval between checks of a feed; at least 5 |
| `PEERTUBE_SEARCH_URL` | `https://search.joinpeertube.org` | The index searched for PeerTube channels and videos; an https origin |
| `MEDIATHEK_URL` | `https://mediathekviewweb.de` | The MediathekViewWeb instance asked for Mediathek feeds and searches; an https origin |
| `SOURCE_URL` | this repository | The source of the running code, which **About Sikio** links (AGPL section 13) |
| `LANGUAGE_CODE` | `en` | The language for visitors whose browser asks for none Sikio speaks |
| `TIME_ZONE` | `UTC` | The zone of new schedules and of dates without a reader's zone |
| `SECURE_HSTS_SECONDS` | `0` | HSTS lifetime; browsers keep it for its whole term, so raise it deliberately |
| `TASKS_STALE_AFTER_MINUTES` | `60` | When a task still running counts as lost and is marked failed |
| `EVENTS_RETENTION_HOURS` | `24` | How far back a reconnecting browser receives missed live events |
| `CACHE_URL` | the database | `db://django_cache?max_entries=N` changes the cache size |
| `LOG_FORMAT` | `json` | `json` or `console` |
| `LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING` or `ERROR` |
| `CSRF_TRUSTED_ORIGINS` | none | Further origins allowed to post; not needed behind one domain |
| `TASKS_BACKEND` | the database | Where tasks wait; keep the default, which the `worker` needs |
| `GRANIAN_*` | | granian's own settings, such as `GRANIAN_WORKERS` |

Never set `DEBUG` in production.
It turns off the checks above and shows error details to visitors.

### Behind the reverse proxy

Sikio expects a proxy that terminates TLS and sets `X-Forwarded-Proto`.
It trusts that header to know a request came over HTTPS.
Without it, the CSRF check refuses every form and every sign-in.
Reach Sikio only through the proxy, or a client could claim HTTPS itself.
Plain HTTP redirects to HTTPS, and cookies carry `Secure`.
Caddy's `reverse_proxy` sets the header and passes server-sent events through unbuffered.

### Health checks

`GET /health` answers `{"status": "ok"}` without touching the database.
`GET /health/ready` also checks the database and the cache, and answers 503 when one fails.
Both answer on the loopback without a matching host name or HTTPS.
Set a health check on `web` only; the worker serves no HTTP.

## Storage

Sikio stores no audio or video.
Browsers load podcast audio from the publisher, and YouTube videos play in the official embed.
Sikio keeps two kinds of data: the database and the picture cache.

The database holds accounts, feeds, entries with their show notes, subscriptions and playback state.
Sikio keeps stored entries, so the database grows with every new entry.

The picture cache holds artwork and thumbnails, each at most 2 MB.
Pages never load publisher pictures directly; Sikio fetches and serves them.
A daily task deletes pictures not served for thirty days.
A lost cache costs nothing but downloads, so it needs no backup.

## Logs

Sikio's own records are JSON objects on stderr, one per line; Docker collects them.
granian and `migrate` write plain text to stdout.
Each JSON line has `event`, `level`, `logger` and `timestamp`.
Lines of a request also carry `request_id` and `user_id`.
A task's lines carry the `request_id` of the request that queued it.

Sikio writes no access log.
Request lines name only the method and the path, without query string, user agent or client address.
Successful requests log at `DEBUG`, 4xx answers at `WARNING`, 5xx answers at `ERROR`.
A failed feed refresh logs at `WARNING` with the feed's id, title, host and reason, never its URL.
A private feed URL may contain a token.
A WebSub callback's token is replaced by an ellipsis.
Tasks log only their failures.
A reverse proxy can write an access log; in Caddy, add a `log` directive.

## Naming or addressing accounts

An account is named by a username or addressed by an email address.
Choose before the first account registers.
A later switch leaves accounts without the identifier the new mode needs.
`migrate` then stops with `ithibati.E002`, and `web` does not start.

The default is a username.
An invitation is a link the inviter shares by any means.
The inviter writes a note that says whom it is for.
The invitee chooses the username.

`ACCOUNT_IDENTITY=email` makes the identifier an email address.
An invitation then names the address, and Sikio mails the link there.
The invitee cannot choose another address.
A member changes their address under Settings, and the link goes to the new address.
Once the member confirms, Sikio writes the new address and notifies the old one.
An account may ask for five address changes a day.

Email mode needs `EMAIL_URL` and a sender in `DEFAULT_FROM_EMAIL`.
Without them, `web` refuses to start (`ithibati.E001`).
For port 465, use `?ssl=True` instead of `?tls=True`.
A failed delivery keeps the invitation and shows its link to the inviter instead.

## Claim the instance

An instance is reachable before it has an account, so the first account needs an invitation from the host:

```sh
docker compose exec web python manage.py claim
```

The command prints the link once.
Only a digest of its token is stored.
The link expires after seven days.
A new claim replaces an unused one.
Once an account exists, the command refuses with exit status 1.
Passkeys are bound to the host of `SITE_URL`, so claim on the final domain.

## Administrators

The claiming account is the administrator: an active superuser with staff status.
Administrators reach `/admin/` from Settings.
The admin site asks for a passkey confirmation, which five idle minutes end.
Its start page groups accounts, sources, libraries and the system's tasks.
There an administrator grants the role to others, removes feeds or entries for everyone, and switches platforms.
The admin refuses to take the role from the last administrator.

## Updates and backups

Backups are the operator's responsibility.
`pg_dump` covers everything Sikio needs, together with `SECRET_KEY`.
Back up before every update, because `web` migrates on start.
Then pull the new image and start it, and check `/health/ready` and a sign-in.

To go back, stop the new version so it cannot migrate again.
Restore the backup, then start the old version.
A reviewed rollback of single migrations is possible with the new version still running:

```sh
docker compose exec web python manage.py migrate sikio 0011
```

That reverts every migration of the app `sikio` after `0011`.

## Background work

Tasks run on the database through django-tasks, so no message broker is needed.

| Task | When | What |
| --- | --- | --- |
| `claim_due_feeds` | every 5 minutes | Queues a refresh for each followed feed due within the next minute |
| `fail_stale_tasks` | every 15 minutes | Marks tasks failed that run longer than `TASKS_STALE_AFTER_MINUTES` |
| `sync_hub` | hourly at :23 | Subscribes followed YouTube channels at Google's hub |
| `prune_stream_events` | hourly at :17 | Deletes live events older than `EVENTS_RETENTION_HOURS` |
| `prune_extension_grants` | hourly at :29 | Deletes unused codes of browser extensions |
| `prune_account_links` | hourly at :41 | Deletes expired invitations and address requests |
| `prune_task_results` | daily at 03:00 | Deletes finished task results older than 14 days |
| `prune_pictures` | daily at 03:17 | Deletes pictures not served for 30 days |

A feed's next check lies a tenth of its newest entry's age ahead.
It is at least `FEED_POLL_MINUTES` and at most one day, unless `FEED_POLL_MINUTES` is longer.
After a failure, the next check waits `FEED_POLL_MINUTES`.
A server may lengthen the interval through `Cache-Control: max-age`, `Retry-After` or the feed's `<ttl>`.
Each check gets a random delay of up to a tenth of its interval, at most ten minutes.
Feeds imported together therefore do not stay in step.

### YouTube channels by WebSub

Google's hub at `pubsubhubbub.appspot.com` announces new videos of YouTube channels.
It needs no API key and no Google account.
`sync_hub` subscribes each followed channel there.
The callback is `SITE_URL/websub/<token>`, with an unguessable token per channel.
The hub verifies it with a GET; only then is the subscription active.
An instance the hub cannot reach keeps polling as before.

A push must carry a valid `X-Hub-Signature`.
It brings the channel's next check forward, and the worker then reads the feed as usual.
A channel with an active subscription is otherwise checked once a day.
Until a pushed video appears in the feed, its channel is checked every `FEED_POLL_MINUTES`.
Subscriptions renew at four fifths of their lease.
A channel nobody follows loses its subscription, and later pushes for it get `410`.
The subscriptions page marks each channel as Live or Polling.

Google learns the callback URL and the channels the instance follows.
`WEBSUB=false` turns the subscriptions off.
Podcasts and PeerTube offer no hub and keep polling.

## Limits at the edge

Sikio limits only what reaches people outside the instance.
An account may create twenty invitations and ask for five address changes a day.
Sign-ins need no limit: passkeys leave nothing to guess, and recovery codes carry 80 bits or more.
Floods of requests are best stopped before they reach Sikio:

- Caddy with the [caddy-ratelimit](https://github.com/mholt/caddy-ratelimit) module, built through `xcaddy`.
- fail2ban on the proxy's access log.
- Your host's or CDN's request limits.

Sign-in sends a few requests per attempt, so allow some dozen per minute and client.
