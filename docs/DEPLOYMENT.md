# Deployment guide

How this project is deployed in the reference environment: Hetzner bare metal,
Proxmox VE as hypervisor, MikroTik CHR routers for internal segmentation, and
the app itself running in Docker Compose on a dedicated VM.

IP addresses below are placeholders (RFC 5737 / RFC 1918) matching the
[network topology diagram](../README.md#network-topology) in the main README.

> **Reference environment vs. your environment**
> The application itself only needs Docker and network reachability to the
> devices you want to monitor. Everything about Hetzner, Proxmox, and the CHR
> router chain below describes how the author's own lab is built — it is not
> a requirement. Deploy on any Docker host, point `.env` at your own device
> IPs, and edit `app/config.py` if you need to add or remove devices.

## Contents

- [0. Prerequisites](#0-prerequisites)
- [1. Infrastructure layout](#1-infrastructure-layout)
- [2. Local development](#2-local-development)
- [3. Production deployment](#3-production-deployment)
  - [Smoke test](#smoke-test)
  - [Exposing the dashboard externally](#exposing-the-dashboard-externally)
- [4. CI/CD](#4-cicd)
- [5. Security checklist](#5-security-checklist)
- [6. Backups](#6-backups)
- [7. Troubleshooting](#7-troubleshooting)
- [8. Rollback](#8-rollback)

## 0. Prerequisites

To run the application itself, you need:

- Docker Engine 24+
- Docker Compose v2 (the `docker compose` plugin — this guide uses v2 syntax
  throughout, not the standalone `docker-compose` binary)
- Python 3.11+ — only needed to run `pytest` outside of Docker (see
  [Local development](#2-local-development))
- Network reachability from wherever Docker runs to the devices you want to
  monitor

Only needed if you're replicating the reference lab, not to run the app:

- A Hetzner (or any) dedicated/bare-metal server
- Proxmox VE as the hypervisor
- MikroTik CHR license or trial, for the router segmentation
- A GitHub repository (for CI and, optionally, image builds)

## 1. Infrastructure layout

- `vmbr0` — public uplink bridge, Proxmox management (`203.0.113.10`)
- `vmbr1` (`172.16.0.0/28`) — management segment: Proxmox, the edge firewall
  (`CHR-FW`). The Docker host's second NIC is also on it, but has no link
  except during OS updates
- `vmbr2`–`vmbr4` — point-to-point links chaining `CHR-FW` through the hub
  router (`CHR-1`) out to the Linux segment gateway (`CHR-2`) and a leaf router (`CHR-3`)
- `vmbr5` (`192.168.10.0/24`) — Linux VM segment (monitored target only)
- `vmbr6` (`172.20.0.0/24`) — Docker host segment (runs the app), a DMZ on a third interface of `CHR-FW`

Each MikroTik CHR exposes the RouterOS API on port 8728 to the collector;
routing between lab segments passes through `CHR-1` as the hub. The collector on
the Docker host reaches the routers and the Linux VM through its segment
gateway, the edge firewall `CHR-FW`, which allows only the collector's ports
(API 8728, SNMP, SSH, ICMP) from the Docker host into the lab.

Diagrams: see the main [README](../README.md#network-topology) and
[`docs/diagrams/`](diagrams/).

## 2. Local development

The full environment variable reference — required secrets and every
default — lives in the README's
[Environment variables](../README.md#environment-variables) section.

```bash
git clone <your-repo-url>
cd network-monitor
cp .env.example .env
# fill in test/dev values for the required secrets (see the link above)
docker compose up --build
```

- Dashboard: [http://localhost:8000](http://localhost:8000) — published on
  `127.0.0.1` only, so it is reachable from the host and nowhere else
- Site (`landing/`, v2): [http://localhost:8001](http://localhost:8001) — the
  page with the live status page, read from Prometheus; also `127.0.0.1` only
- PostgreSQL is not exposed on the host — reach it via
  `docker compose exec postgres sh -c 'psql -U "$POSTGRES_USER" "$POSTGRES_DB"'`
  (the container's own variables, as in [Backups](#6-backups))

Running the unit tests without containers requires the app's dependencies
on your `PYTHONPATH` first — `tests/test_parsers.py` imports collector
modules that pull in `paramiko` and `librouteros`:

```bash
python -m venv .venv && source .venv/bin/activate    # Windows: .venv\Scripts\activate
pip install -r app/requirements-dev.txt
pytest tests/
```

## 3. Production deployment

The server pulls this repository with a **read-only deploy key**: a key
that is added to this one repository (GitHub → repository → Settings → Deploy
keys, "Allow write access" left off), never to an account. It can read this
repository and nothing else, so a stolen server cannot push code or read
other repositories. Create the key on the server and point `github.com` at it
first, so no other key is offered:

```bash
ssh-keygen -t ed25519 -N '' -C "deploy key" -f ~/.ssh/network-monitor-deploy
printf 'Host github.com\n  HostName github.com\n  User git\n  IdentityFile ~/.ssh/network-monitor-deploy\n  IdentitiesOnly yes\n' >> ~/.ssh/config
cat ~/.ssh/network-monitor-deploy.pub     # add this line as the deploy key
ssh -T git@github.com                     # expect: Hi <owner>/<repository>! You've successfully authenticated
```

To switch an existing checkout, run `git remote set-url origin <ssh-url>`,
then `git fetch origin`, `git reset --hard origin/main` and
`docker compose up -d --build` in the same directory. Keep the directory:
the PostgreSQL volume is named after it, and a fresh clone elsewhere starts
with an empty database.

```bash
cd /opt
git clone git@github.com:<owner>/<repository>.git network-monitor
cd network-monitor
cp .env.example .env
# edit .env with real credentials — never commit this file. Required, no default:
#   POSTGRES_PASSWORD, MIKROTIK_USERNAME, MIKROTIK_PASSWORD,
#   LINUX_SSH_USERNAME, LINUX_SSH_PASSWORD,
#   SNMP_USERNAME, SNMP_AUTH_PASSWORD, SNMP_PRIV_PASSWORD,
#   GRAFANA_ROOT_URL, GRAFANA_ADMIN_PASSWORD,
#   TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID, HEALTHCHECKS_PING_URL
# (what each one is: README "Environment variables")

# SSH host keys for the monitored Linux target. Do this BEFORE the first `up`:
# Docker creates a directory at a missing bind-mount source, and the symptom is
# then an unexplained host-key rejection from the collector.
ssh-keyscan <linux-vm-host> > known_hosts
chmod 600 known_hosts

docker compose up -d --build
```

Verify the containers came up:

```bash
docker compose ps
docker compose logs -f flask-web
docker compose logs -f python-collector
```

### Smoke test

Confirm the pipeline actually works end to end, not just that the containers
are running. `main.py` runs one collection pass immediately at startup, so
data should appear within about a minute — no need to wait for a full
`COLLECT_INTERVAL_MINUTES` cycle:

```bash
# API responds with JSON
curl -s http://localhost:8000/api/metrics | head

# the application considers itself healthy (503 here means PostgreSQL is down)
curl -si http://localhost:8000/health | head -1

# the collector completed at least one full cycle
docker compose logs python-collector | grep "Collection cycle END"
```

Treat the deployment as healthy when:

- `docker compose ps` shows all three containers running, with `postgres`
  reporting `healthy`
- `/api/metrics` returns a JSON body with a `devices` array (populated after
  the first collection cycle)
- the collector log contains a `=== Collection cycle END ===` line
- the dashboard renders at [http://localhost:8000](http://localhost:8000)
  with device rows
- `curl -si http://localhost:8000/health` returns `200`

### Do not edit docker-compose.yml on the server

If production needs a setting the committed file does not have, change the file
in the repository and deploy it — do not edit it in place on the server, and in
particular do not hide the edit with `git update-index --assume-unchanged`.

That combination leaves the only copy of the working configuration on one disk,
invisible to `git status`, absent from every backup and clone, and it makes the
next `git pull` either conflict or silently skip the file. A setting that
belongs only to one environment goes in `.env`, or in a
`docker-compose.override.yml` that is committed and documented.

To check whether a file has been hidden this way:

```bash
git ls-files -v docker-compose.yml     # H = normal, h = assume-unchanged, S = skip-worktree
git update-index --no-assume-unchanged docker-compose.yml   # undo
```

### Exposing the dashboard externally

Only HTTPS should ever be exposed publicly — the Flask/Gunicorn port must stay
internal to the Docker network. In the reference setup Cloudflare fronts the
site, and Proxmox does DNAT for port 443 only, straight to the Docker host, with
the edge router (`CHR-FW`) acting as a transit hop only:

```bash
iptables -t nat -A PREROUTING -i vmbr0 -p tcp --dport 443 -j DNAT --to-destination <docker-host-ip>:443
```

with iptables rules that accept the DNAT'd traffic only from Cloudflare's
published IP ranges, saved persistently (e.g.
`netfilter-persistent save`). Port 80 is not forwarded: Cloudflare redirects
HTTP to HTTPS at its edge. Nginx on the Docker host terminates TLS in front of
Gunicorn.

If DNAT via a router/hypervisor isn't your setup, a host firewall rule (e.g.
`ufw allow proto tcp to any port 443`) achieves the same thing; if a CDN
fronts the origin, restrict inbound 443 to that provider's published IP ranges
instead of the whole internet.

## 4. CI/CD

`.github/workflows/ci.yml` runs on every push/PR to `main` and `develop`:
`ruff check .`, `ruff format --check .`, a gitleaks secret scan with
`.gitleaks.toml`, and `pytest tests/`. There is no automated deploy step in this repo — production
deployment above is a manual `git pull && docker compose up -d --build` on the
Docker host. Wiring that into the workflow (build → push image → SSH deploy)
is a natural next step but out of scope for the portfolio version.

## 5. Security checklist

- [x] PostgreSQL port not exposed on the host — internal `monitor-net` only
- [x] Gunicorn workers never call `db.init_db()` on import — only the collector does, at startup
- [x] Alert deduplication — no duplicate open alerts for the same device/severity/message
- [ ] `.env` with real secrets — never committed, rotated outside of git
- [ ] `FLASK_DEBUG=false` in production
- [ ] Strong PostgreSQL password (20+ chars)
- [ ] SSH access to collector-monitored hosts is key-based, not password, where possible
- [ ] Firewall rules restrict the collector to the known CHR/Linux VM IPs
- [ ] TLS terminated in front of Gunicorn
- [ ] Database backups automated (see [Backups](#6-backups))

## 6. Backups

Minimal PostgreSQL dump/restore using the `postgres` service. The commands
run `sh -c` inside the container, so `POSTGRES_USER` and `POSTGRES_DB` come
from the container's environment (the values from `.env`, or the `monitor`
defaults that `docker-compose.yml` sets, see
[Environment variables](../README.md#environment-variables)); the host shell
does not need them exported:

```bash
# backup
docker compose exec -T postgres sh -c 'pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB"' > backup_$(date +%F).sql

# restore
docker compose exec -T postgres sh -c 'psql -U "$POSTGRES_USER" "$POSTGRES_DB"' < backup_YYYY-MM-DD.sql
```

This isn't wired into a scheduler. The straightforward way to make it
"automated" (per the checklist above) is a host cron job running the backup
command daily and shipping the resulting `.sql` file off-box — left to the
deployer, since the right destination (object storage, another host, etc.)
depends on the environment.

## 7. Troubleshooting

| Symptom | Likely cause | Action |
|---|---|---|
| Dashboard loads but shows no devices | First collection cycle hasn't run yet, or every collector failed | Check `docker compose logs python-collector`; collection runs once immediately at startup, then every `COLLECT_INTERVAL_MINUTES` |
| `Connection failed to <device> (<host>:<port>)` in collector logs | RouterOS API disabled or blocked by firewall on that CHR | Enable `/ip service api` on the router; allow the port from the collector's host/segment |
| `SSH connection failed to <device>` in collector logs | Wrong SSH credentials, host unreachable, or `sshd` not listening | Check `LINUX_SSH_USERNAME`/`LINUX_SSH_PASSWORD`, network reachability, and that `sshd` is running |
| `Host unreachable: <device>` warning alert | ICMP blocked between the collector and the device | Expected if ping is firewalled on that segment; verify the intended firewall rules match |
| Collector or web container exits immediately with `Missing required environment variable: <NAME>` | A required secret is unset in `.env` | Set the secrets the collector and the dashboard check — see [Environment variables](../README.md#environment-variables) |
| Every `docker compose` command stops with `required variable <NAME> is missing a value: set <NAME> in .env` | `POSTGRES_PASSWORD` or a secret the v2 stack needs (SNMP, Grafana, Telegram, healthchecks.io) is unset or empty in `.env` | Set it in `.env` — the full list is in [Environment variables](../README.md#environment-variables) |
| Collector fails to connect to the database on first start | Race between collector startup and Postgres becoming ready | `docker-compose.yml` already sets `depends_on: condition: service_healthy`; if running Postgres manually outside Compose, wait for `pg_isready` first |

## 8. Rollback

**Restart** (same code, e.g. to clear transient state):

```bash
docker compose down
docker compose up --build
```

**Version rollback** (deploy a previous release):

```bash
git checkout v1.0          # or any earlier tag or commit
docker compose up -d --build
```

Releases are tagged (`v1.0` is this version); the tag is what gives this
command something to check out.

**Full data reset** (dev/staging only — this destroys the `pg_data` volume):

```bash
docker compose down -v
docker compose up --build
```
