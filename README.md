# Network Monitor

[![CI](https://github.com/maxim-rev/network-monitor-pub/actions/workflows/ci.yml/badge.svg)](https://github.com/maxim-rev/network-monitor-pub/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.11-blue.svg)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

v1 ran on [lab-edge.de](https://lab-edge.de) until it was replaced by v2.
This repository starts from a snapshot of v1 (tag `v1.0`); the history of its
development is not published.

A self-hosted network monitoring system for a Proxmox-based homelab. The collector polls three MikroTik CHR routers and a Linux VM via their native APIs, stores time-series metrics in PostgreSQL, and serves them through a Flask dashboard with live charts and alert tracking.

Designed as a portfolio project demonstrating multi-protocol collection (RouterOS API + SSH + ICMP), containerised deployment, and a from-scratch infrastructure built on Hetzner bare metal with Proxmox KVM virtualisation.

## Stack

| Layer | Technology |
|---|---|
| Runtime | Python 3.11 |
| Web framework | Flask, Gunicorn |
| Database | PostgreSQL 15 |
| Containerisation | Docker, Docker Compose |
| MikroTik collection | RouterOS API via `librouteros` |
| Linux collection | SSH via `paramiko` |
| Scheduling | `schedule` library |
| Frontend charts | Chart.js |

## Architecture

Three containers run the application:

| Container | Role |
|---|---|
| `postgres` | Stores device state, metrics, and alerts |
| `python-collector` | Polls all targets on a configurable interval (default 5 min), writes to the database |
| `flask-web` | Serves the dashboard UI and `/api/metrics` JSON endpoint |

Monitored targets:

- **CHR-1, CHR-2, CHR-3** — MikroTik Cloud Hosted Routers via RouterOS API (port 8728): CPU, RAM, uptime, per-interface RX/TX
- **Linux VM** — Ubuntu Server via SSH: CPU, RAM, uptime, disk, interface traffic

Each collector module (MikroTik, Linux, Ping) runs independently — a failure in one does not interrupt the others.

### HTTP endpoints

| Route | Returns |
|---|---|
| `/` | The dashboard |
| `/api/metrics` | Latest metrics and open alerts as JSON; the page polls it every 10s |
| `/health` | `200` with `{"status":"ok"}`, or `503` when PostgreSQL is unreachable |

`/health` exists because `/` is not a health signal: the dashboard renders an
empty page when the database is down, so a `200` from `/` proves only that
Gunicorn is alive. Point container healthchecks and uptime monitors at
`/health`.

### How it is served in production

```
Nginx :443 (TLS)  →  proxy_pass http://127.0.0.1:8000
                  →  Docker publish 127.0.0.1:8000:8000
                  →  flask-web container, Gunicorn 0.0.0.0:8000
```

Gunicorn is published on **loopback only**. Nginx terminates TLS, sets the
security headers and forwards the real client IP; publishing Gunicorn on
`0.0.0.0` would let a request reach the application past all of that.

## Quick start

**Prerequisites:** Docker Engine, Docker Compose

```bash
cp .env.example .env
# Edit .env: set DB credentials, device IPs, MikroTik API credentials, SSH credentials
ssh-keyscan <linux-vm-host> > known_hosts   # before the first up, see below
docker compose up --build
```

Open [http://localhost:8000](http://localhost:8000). The port is published on
`127.0.0.1` only — see [How it is served in production](#how-it-is-served-in-production).

### First connection to the Linux target

The collector verifies the SSH host key, so the target's key has to be known
**before the first `docker compose up`**:

```bash
ssh-keyscan <linux-vm-host> > known_hosts
```

`known_hosts` is gitignored and bind-mounted read-only into the collector at the
path in `LINUX_SSH_KNOWN_HOSTS` (default `/app/known_hosts`).

> No `-H`. Hashing hides *which* hosts a known_hosts file refers to, which
> matters on a shared workstation and not at all in a container that monitors
> one target read from `.env`. Unhashed entries are greppable, which is worth
> more here than hiding an address the configuration already states.

> **Create the file first.** Docker creates a *directory* at a bind-mount source
> that does not exist, and the symptom is then an unexplained host-key
> rejection. The collector logs an explicit message when it finds a directory
> there, but the fix is to remove it and run the `ssh-keyscan` above.

If you would rather accept the key on first connection, set
`LINUX_SSH_STRICT_HOST_KEY=false`. It logs a warning on every cycle and should
not be left that way: anything on the path between the collector and the target
can otherwise present its own key and read the SSH credentials in clear.

## Environment variables

A working template with dev-safe defaults lives in
[`.env.example`](.env.example). The collector and the dashboard
([`app/config.py`](app/config.py)), the site
([`landing/config.py`](landing/config.py)) and `docker-compose.yml` itself
check the values.

### Required (no default)

The collector and the dashboard stop at startup without these, with
`Missing required environment variable: <NAME>`:

| Variable | Description |
|---|---|
| `MIKROTIK_USERNAME` | RouterOS API username, shared by CHR-1/2/3 |
| `MIKROTIK_PASSWORD` | RouterOS API password, shared by CHR-1/2/3 |
| `LINUX_SSH_USERNAME` | SSH username for the monitored Linux VM |
| `LINUX_SSH_PASSWORD` | SSH password for the monitored Linux VM |

`docker compose` refuses to run at all without these (every command,
`docker compose config` included), with
`required variable <NAME> is missing a value: set <NAME> in .env`:

| Variable | Description |
|---|---|
| `POSTGRES_PASSWORD` | PostgreSQL password for the `monitor` role; run outside Docker, the collector and the dashboard also stop without it |
| `SNMP_USERNAME` | SNMPv3 user on the routers, read by snmp-exporter |
| `SNMP_AUTH_PASSWORD` | SNMPv3 authentication password, at least 8 characters |
| `SNMP_PRIV_PASSWORD` | SNMPv3 privacy (encryption) password, at least 8 characters |
| `GRAFANA_ROOT_URL` | Public Grafana address including the `/grafana/` sub-path |
| `GRAFANA_ADMIN_PASSWORD` | Grafana admin password; applies only when the `grafana_data` volume is first created |
| `TELEGRAM_BOT_TOKEN` | Bot token from @BotFather; Alertmanager sends alerts with it |
| `TELEGRAM_CHAT_ID` | Chat the bot writes alerts to (a group's id starts with `-100`) |
| `HEALTHCHECKS_PING_URL` | healthchecks.io ping URL for the `Watchdog` alert (dead man's switch); keep it secret |

### Everything else (has a default)

| Variable | Default | Description |
|---|---|---|
| `POSTGRES_DB` | `monitor` | Database name |
| `POSTGRES_USER` | `monitor` | Database role |
| `POSTGRES_HOST` | `postgres` | DB hostname — override for local (non-Docker) runs |
| `POSTGRES_PORT` | `5432` | DB port |
| `FLASK_HOST` | `0.0.0.0` | Bind address **inside the container**; Docker publishes it to `127.0.0.1` |
| `FLASK_PORT` | `8000` | Bind port |
| `FLASK_DEBUG` | `false` | Keep `false` in production |
| `POSTGRES_POOL_MIN` | `1` | Connection pool floor |
| `POSTGRES_POOL_MAX` | `8` | Connection pool ceiling; must be >= the floor |
| `LINUX_SSH_STRICT_HOST_KEY` | `true` | Verify the SSH host key. Leave on |
| `LINUX_SSH_KNOWN_HOSTS` | `/app/known_hosts` | Host-key file the collector loads |
| `COLLECT_INTERVAL_MINUTES` | `5` | Polling interval in minutes, 1–1440 |
| `CHR1_HOST`, `CHR1_PORT`, `CHR1_ENABLED` | `10.0.3.1`, `8728`, `true` | CHR-1 RouterOS API endpoint |
| `CHR2_HOST`, `CHR2_PORT`, `CHR2_ENABLED` | `10.0.2.2`, `8728`, `true` | CHR-2 RouterOS API endpoint |
| `CHR3_HOST`, `CHR3_PORT`, `CHR3_ENABLED` | `10.0.3.2`, `8728`, `true` | CHR-3 RouterOS API endpoint |
| `LINUX_VM_HOST`, `LINUX_VM_PORT`, `LINUX_VM_ENABLED` | `192.168.10.10`, `22`, `true` | Monitored Linux VM SSH endpoint |
| `SITE_SOURCE_URL` | empty | Site link to the public repository; hidden while empty. Each `SITE_*` value is `https://...` or a path starting with a single `/`; anything else stops the site at startup |
| `SITE_DASHBOARD_URL` | empty | Site link to the dashboards, e.g. `/grafana/`; hidden while empty |
| `SITE_GITHUB_PROFILE_URL` | empty | Site footer link to a GitHub profile; hidden while empty |

`docker-compose.yml` gives the `postgres` container the same `monitor`
defaults for `POSTGRES_DB` and `POSTGRES_USER`, so with both unset the
database and the app still agree. Change them before the first `up`: the
postgres image reads them only when the `pg_data` volume is first created.

Host defaults above match the reference lab topology in
[Network topology](#network-topology) — override them in `.env` to point at
your own devices; no code or database migration is required to add, remove,
or repoint a device.

## Project structure

```
network-monitor/
├── app/
│   ├── Dockerfile               # Single image for both collector and web containers
│   ├── requirements.txt
│   ├── requirements-dev.txt     # requirements.txt plus pytest
│   ├── main.py                  # Collector entry point — runs jobs on a schedule
│   ├── app.py                   # Flask app — dashboard + /api/metrics endpoint
│   ├── config.py                # Configuration from env vars; device list definition
│   ├── db.py                    # Schema creation, UPSERT helpers, aggregation queries
│   ├── collector/
│   │   ├── mikrotik_collector.py   # RouterOS API: system + interface metrics
│   │   ├── linux_collector.py      # SSH: CPU, RAM, uptime, disk, net
│   │   └── ping_checker.py         # ICMP latency for all enabled devices
│   └── templates/
│       └── index.html           # Dark-themed dashboard (Chart.js, auto-refresh 10s)
├── docker-compose.yml
├── .env.example
├── ruff.toml                     # Lint and format rules enforced in CI
├── .gitleaks.toml                # Secret scan configuration
├── .github/workflows/ci.yml      # Lint, format check, secret scan, tests
├── tests/
│   └── test_parsers.py           # Pure unit tests — no device, no database
└── docs/
    ├── DEPLOYMENT.md             # Infra layout + deployment steps (redacted)
    ├── diagrams/                 # Lab diagrams: draw.io sources and PNG exports
    └── images/                   # Dashboard screenshots
```

## Dashboard

The dashboard polls `/api/metrics` every 10 seconds and renders:

- **Summary cards** — total devices, online count, offline count, active alert count
- **Device table** — live status indicator, name, IP, type, CPU %, RAM (MB), disk usage, ping latency, uptime
- **Charts** — CPU load over time, RAM usage, ping latency, RX/TX traffic (one series per device)
- **Alerts table** — timestamped log of collection errors and reachability warnings, colour-coded by severity

## Screenshots

**Dashboard** — summary counters, the device table, and live charts for CPU,
RAM, ping latency and per-interface traffic. The page refreshes `/api/metrics`
every 10 seconds.

![Dashboard overview](docs/images/dashboard.png)

**Alerts** — the collector records a row when a device stops answering, and the
table shows what has not been cleared. The entries below are real: a network
outage that took every device unreachable at once, and a host-key rejection from
a later deployment.

![Active alerts, below the charts](docs/images/alerts.png)

## Known limitations

This is the first version of the project. These are the gaps its author knows
about; the next version replaces the custom collection with a standard
monitoring stack to close them.

- **Traffic is shown as lifetime counters, not as speed.** The collector stores
  the interface byte counters as they are. The charts therefore show
  ever-growing totals instead of bits per second, and a router reboot resets
  them to zero.
- **Alerts never resolve.** An alert is recorded when a device stops answering,
  and an identical open alert is not recorded twice. When the device recovers,
  nothing closes the alert: the `resolved` column exists but is never set. A
  second outage of the same device with the same message is therefore not
  recorded again.
- **Nobody is notified.** Alerts only appear on the dashboard. There is no
  e-mail or chat message, and nothing tells you when the collector itself stops
  working.
- **Collection is sequential.** One cycle polls the devices one after another,
  so a single slow or unreachable device delays all the others.
- **The Linux VM is reached with a password.** SSH key login for the collector
  is not implemented.
- **Data is kept as raw samples.** There is no rate calculation, downsampling or
  retention policy, so long-term history is limited to what fits in PostgreSQL.

## Network topology

The lab runs on one Hetzner bare-metal server under Proxmox VE; every router and
guest is a virtual machine. The diagrams show the private addressing only.

![Layer 3 overview: subnets and gateways](docs/diagrams/homelab-l3.png)

The collector on `docker-01` sits in a DMZ on the third leg of the edge firewall
CHR-FW. It reaches the three routers and the monitored Linux VM (`ubuntu-server`,
behind CHR-2) through CHR-FW and the hub router CHR-1; the firewall allows only
the ports the collector needs.

More views, with draw.io sources next to them in [`docs/diagrams/`](docs/diagrams/):

- [Structure](docs/diagrams/homelab-structure.png): roles, segments, the public
  path through Cloudflare and admin access over WireGuard
- [Layer 2](docs/diagrams/homelab-l2.png): Proxmox bridges and which VM port
  sits on which bridge
