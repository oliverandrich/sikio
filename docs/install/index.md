---
description: What Sikio needs, and which installation guide fits.
---

# Install Sikio

Sikio runs as a container image beside PostgreSQL.
One image runs two processes: `web` serves the pages, `worker` checks the sources.

| | Public address | Tailscale network |
| --- | --- | --- |
| Reachable from | anywhere, for members | devices in your tailnet |
| Needs | a domain and a reverse proxy | a tailnet |
| TLS certificate | from Caddy | from Tailscale |
| Guide | [Run Sikio with Docker](docker.md) | [Run Sikio on a tailnet](tailscale.md) |

Passkeys are bound to the address, so choose the final one before you create the first account.

After the installation, [Operations](../operations.md) covers settings, logs, updates and backups.
