# Run Sikio with Docker

This guide runs Sikio with Docker Compose on a Linux host, behind Caddy.
Caddy obtains the TLS certificate.
The last steps claim the instance and register your passkey.
[Operations](../operations.md) documents every setting.
For a server without a public address, see [Run Sikio on a tailnet](tailscale.md).

## What you need

- A Linux host, amd64 or arm64, with Docker Engine and the Compose plugin.
- A domain name that resolves to the host, for example `sikio.example.org`.
  Passkeys are bound to that domain, so use the final one from the start.
- Caddy, or another reverse proxy that terminates TLS and sets `X-Forwarded-Proto`.

The image is `ghcr.io/oliverandrich/sikio`.
Each version is tagged `X.Y.Z`, `X.Y` and `latest`.
The `X.Y` tag follows patch releases, which are meant to contain no migrations.
A new minor version may migrate; switch to it by changing the tag.

One image runs two processes:

- `web` serves the pages and migrates the database as it starts.
- `worker` runs background tasks, such as feed refreshes and imports.
  It also queues recurring tasks, such as the feed checks every five minutes.

## 1. Lay out the directory

```sh
mkdir -p /opt/sikio && cd /opt/sikio
curl -fsSLO https://raw.githubusercontent.com/oliverandrich/sikio/main/docs/compose.yaml
```

[compose.yaml](../compose.yaml) runs the three processes and PostgreSQL 18.
Sikio needs PostgreSQL 15 or later and is tested with 18.
It publishes the web port on the loopback only, for Caddy.
Replace `sikio.example.org` with your domain in `SITE_URL` and `ALLOWED_HOSTS`.

## 2. Write the secrets

`SECRET_KEY` signs sessions and links.
Changing it later signs every member out.
The database password goes into a URL, so it holds letters and digits only.

```sh
umask 077
printf 'SECRET_KEY=%s\n' "$(openssl rand -base64 48 | tr -d '\n')" > sikio.env
printf 'POSTGRES_PASSWORD=%s\n' "$(openssl rand -hex 24)" > .env
```

Compose reads `.env` for the password in `compose.yaml`.
Add further settings to `sikio.env`, one `NAME=value` per line.
[Operations](../operations.md#settings) lists them.
Keep both files out of version control.

## 3. Start it

```sh
docker compose up -d
docker compose logs -f web
```

The first start creates the tables.
The line `Listening at: http://0.0.0.0:8000` means the server accepts requests.
Check it from the host:

```sh
curl -fsS http://127.0.0.1:8000/health/ready
```

The answer is `{"status": "ok", ...}` once the database and the cache answer.

## 4. Put Caddy in front

```caddyfile
sikio.example.org {
	encode zstd gzip
	reverse_proxy 127.0.0.1:8000
}
```

[Caddyfile](../Caddyfile) holds the same block.
Caddy sets `X-Forwarded-Proto`, which Sikio trusts to know a request came over HTTPS.
Reach Sikio only through Caddy, or a client could claim HTTPS itself.
If Caddy serves Sikio on a tailnet, [turn HTTP/3 off](tailscale.md#with-caddy-on-a-tailnet).
Reload Caddy and open `https://sikio.example.org`.

## 5. Claim the instance

The first account needs an invitation from the host:

```sh
docker compose exec web python manage.py claim
```

The command prints a link once.
Open it, enter a username, or an address in email mode, and create a passkey.
Save the recovery codes on the next page; they are shown only once.
This account becomes the administrator.
The link expires after seven days.
A lost link is replaced by running the command again.
Once an account exists, the command refuses.

Further members join through invitations under Settings, then Invitations.

## 6. Back up

The database holds every account, library and setting.
The volume `sikio-data` holds only the picture cache, which Sikio downloads again.
Back up the database while Sikio runs:

```sh
docker compose exec -T db pg_dump -U sikio sikio | gzip > sikio-$(date +%F).sql.gz
```

Keep `sikio.env` and `.env` with the backup.

## 7. Update

Read the version's entry in the [changelog](https://github.com/oliverandrich/sikio/blob/main/CHANGELOG.md) first.
Back up, then:

```sh
docker compose pull
docker compose up -d
docker compose logs -f web
```

The new `web` migrates the database before it serves.
The worker starts after it.
For a new minor version, change the tag in `compose.yaml` before pulling.
An older version cannot undo a newer version's migrations, so going back means restoring the backup.

## Beside caddy-docker-proxy and a shared PostgreSQL

A host may run one PostgreSQL server and one Caddy for several services.
Here [caddy-docker-proxy](https://github.com/lucaslorentz/caddy-docker-proxy) reads its configuration from container labels.
PostgreSQL is `postgres` on the network `db`, and Caddy sits on the network `caddy`.
Create a database and its owner for Sikio:

```sql
CREATE ROLE sikio LOGIN PASSWORD '…';
CREATE DATABASE sikio OWNER sikio;
```

A migration creates the `pg_trgm` extension for the library's search.
Since PostgreSQL 13 the database owner may create it.

Use [compose.caddy-docker-proxy.yaml](../compose.caddy-docker-proxy.yaml) instead of `compose.yaml`.
Its `web` service carries the labels and joins both networks:

```yaml
labels:
  caddy: sikio.example.org
  caddy.reverse_proxy: "{{upstreams 8000}}"
```

No port is published; Caddy reaches `web` on the `caddy` network.
The worker joins `db` only.
Write `SIKIO_DB_PASSWORD` instead of `POSTGRES_PASSWORD` into `.env`, letters and digits only.
Keep `sikio.env` with `SECRET_KEY` from step 2.
Claim the instance as in step 5.
Back up through your PostgreSQL server's own routine.

## Storage on the host

The examples keep the picture cache in the named volume `sikio-data`.
The image runs as a user without root rights.
A named volume takes the owner of `/data` from the image on its first use.
A bind mount of a host directory does not, so make that directory writable by user id 1000 first.
`docker compose exec web id` prints the user id.
