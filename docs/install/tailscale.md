# Run Sikio on a tailnet

This guide runs Sikio for the devices of a [Tailscale](https://tailscale.com) network only.
It suits a home server or a NAS without a public address.
A Tailscale container replaces Caddy.
It terminates TLS and forwards to Sikio.
No port is published.

If Caddy already serves your tailnet, read [With Caddy on a tailnet](#with-caddy-on-a-tailnet).

## What you need

- A Linux host, amd64 or arm64, with Docker Engine and the Compose plugin.
- A tailnet in which you may change the DNS settings and create auth keys.
- Tailscale on every device that opens Sikio.

Sikio is reachable at `https://sikio.<tailnet>.ts.net`.
The [DNS page](https://console.tailscale.com/admin/dns) of the admin console shows your tailnet's name.
Passkeys are bound to that address, so choose the machine and tailnet names before the first start.

## 1. Prepare the tailnet

1. On the [DNS page](https://console.tailscale.com/admin/dns), enable MagicDNS.
2. Under **HTTPS Certificates** on the same page, select **Enable HTTPS**.
   The machine's full name then appears in a [public certificate log](https://tailscale.com/kb/1153/enabling-https).
   Sikio itself stays private.
3. On the [Keys page](https://console.tailscale.com/admin/settings/keys), select **Generate auth key**.
   A one-off key is enough.

## 2. Lay out the directory

```sh
mkdir -p /opt/sikio/ts-config && cd /opt/sikio
base=https://raw.githubusercontent.com/oliverandrich/sikio/main/docs
curl -fsSL "$base/compose.tailscale.yaml" -o compose.yaml
curl -fsSL "$base/tailscale-serve.json" -o ts-config/serve.json
```

[compose.tailscale.yaml](../compose.tailscale.yaml) runs Sikio, PostgreSQL 18 and Tailscale.
Replace `sikio.example.ts.net` with your address in `SITE_URL` and `ALLOWED_HOSTS`.
For another machine name, change `TS_HOSTNAME` as well.
[tailscale-serve.json](../tailscale-serve.json) needs no change: Tailscale fills in the address.

The file sets `WEBSUB` to `false`, since [Google's hub](../operations.md#youtube-channels-by-websub) cannot reach a tailnet.
New YouTube videos arrive with the regular checks instead.

## 3. Write the secrets

```sh
umask 077
printf 'SECRET_KEY=%s\n' "$(openssl rand -base64 48 | tr -d '\n')" > sikio.env
printf 'POSTGRES_PASSWORD=%s\n' "$(openssl rand -hex 24)" > .env
printf 'TS_AUTHKEY=%s\n' 'tskey-auth-…' > ts.env
```

Put your auth key into the last line.
The [Docker guide](docker.md#2-write-the-secrets) explains the other two.

## 4. Start it

```sh
docker compose up -d
docker compose exec tailscale tailscale serve status
```

The second command prints the address Sikio answers at.
If it ends in a number, such as `sikio-1`, the name was taken.
Remove the old machine from the [Machines page](https://console.tailscale.com/admin/machines) and rename the new one, or adjust `SITE_URL` and `ALLOWED_HOSTS`.
The first request takes a few seconds longer, while Tailscale fetches the certificate.

The volume `tailscale-state` keeps the machine signed in.

A machine's sign-in [expires after 180 days](https://tailscale.com/kb/1028/key-expiry) by default.
Sikio is then unreachable.
On the Machines page, open the machine's menu and select **Disable Key Expiry**.

Tailscale's default access rules let every device of the tailnet reach every port of a machine.
Other devices then reach Sikio on port 8000 as well, past the TLS proxy.
To close it, replace the rule that allows everything on the [Access controls page](https://console.tailscale.com/admin/acls).
[Allow only port 443](https://tailscale.com/kb/1018/acls) of this machine, and keep rules for your other machines.

If every page answers 502 after the Tailscale container restarted on its own, run `docker compose restart web`.

Claim the instance as in [step 5 of the Docker guide](docker.md#5-claim-the-instance).
[Backups](docker.md#6-back-up) and [updates](docker.md#7-update) work as described there.

## With Caddy on a tailnet

Turn HTTP/3 off if Caddy serves Sikio on a tailnet.
Caddy offers HTTP/3 by default, and Safari switches to it after the first visit.
Over a tailnet such connections can stall: pictures stop partway, and pages stay empty for a minute or longer.
Chrome and other browsers can work at the same time.

Put this block at the top of the Caddyfile, before the first site:

```caddyfile
{
	servers {
		protocols h1 h2
	}
}
```

If the file already starts with a block without an address, add `servers` to that block.
Restart Caddy, then quit and reopen Safari.
Set `WEBSUB=false` in `sikio.env` here as well.
