# Network Monitor

[![CI](https://github.com/maxim-rev/network-monitor-pub/actions/workflows/ci.yml/badge.svg)](https://github.com/maxim-rev/network-monitor-pub/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.11-blue.svg)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

Self-hosted monitoring for my Proxmox homelab: four MikroTik routers and a Linux
VM, watched by Prometheus, shown in Grafana, with alerts in Telegram.

**Live:** [lab-edge.de](https://lab-edge.de) (status page) ·
[lab-edge.de/grafana](https://lab-edge.de/grafana/) (dashboards, read-only)

![The site at lab-edge.de with the live status page](docs/images/site.png)

## What it does

- **Watches every device:** CPU, memory, traffic per interface and uptime of
  the routers over SNMPv3, the same for the Linux VM through
  `node_exporter`, and a ping to every device every 30 seconds.
- **Shows it:** five Grafana dashboards (overview, interfaces, latency, Linux
  VM, monitoring health) and a public status page that says for a fixed list
  of devices whether each is up, down or unknown.
- **Alerts once, then says it is fine again:** nine alert rules. A device
  that stays down for two minutes sends one Telegram message, and one more
  when it is back. Devices behind a failed router stay quiet.
- **Watches itself:** one alert always fires and pings healthchecks.io. When
  the pings stop, I get a message that the monitoring itself is down.

![Grafana overview dashboard](docs/images/grafana-overview.png)

## Architecture

```text
visitor ─► Cloudflare ─► nginx ─┬─► site (Flask) ─┐
                                └─► Grafana ──────┤ read
                                                  ▼
routers ◄── SNMPv3 ── snmp_exporter ◄──────── Prometheus ─► Alertmanager ─┬─► Telegram
devices ◄── ICMP ──── blackbox_exporter ◄─────┤                           └─► healthchecks.io
Linux VM: node_exporter :9100 ◄───────────────┘                               (Watchdog)
```

Everything except `node_exporter`, which runs on the Linux VM itself, sits on
one VM in its own DMZ: nginx on the host, the rest in one Docker Compose stack.
Only nginx is reachable from outside; every container port is bound to
`127.0.0.1`. Prometheus pulls all data itself; Grafana and the site only read
from it.
The lab and its addressing: [Network topology](#network-topology).

## Technologies and why

| Technology | Why it is here |
|---|---|
| Proxmox VE, MikroTik CHR | The lab: one bare-metal server, every router and server is a VM |
| Prometheus + exporters | Standard pull-based monitoring instead of my own collectors |
| SNMPv3 | Authenticated and encrypted, unlike SNMP v1/v2c |
| Grafana | Dashboards as code (provisioned JSON), public read-only |
| Alertmanager | Deduplication, "resolved" messages, inhibit rules by topology |
| Flask | The site and its status page, which asks Prometheus |
| Docker Compose, nginx, Cloudflare | One stack to deploy; TLS and the only public entry |
| pytest, promtool, gitleaks, GitHub Actions | Every change is linted, tested and scanned for secrets |

## Quick start

You need Docker Engine and Docker Compose v2. On the devices: an SNMPv3 user
on every router and `node_exporter` on the Linux VM.

1. Copy `.env.example` to `.env` and set the
   [required variables](docs/DEPLOYMENT.md#9-environment-variables)
   (passwords, SNMPv3 user, Telegram, healthchecks.io); the rest have working
   defaults. For a local run set `GRAFANA_ROOT_URL=http://localhost:3000/grafana/`.
2. Point the stack at your devices: their addresses are in
   `monitoring/prometheus/prometheus.yml` (the list of files is in
   [DEPLOYMENT.md](docs/DEPLOYMENT.md#9-environment-variables)).
3. Start it:

```bash
ssh-keyscan <linux-vm-host> > known_hosts    # SSH host key for the v1 collector
docker compose up -d --build
```

Then open the site at <http://localhost:8001> and Grafana at
<http://localhost:3000/grafana/>. The production setup behind nginx, backups
and troubleshooting: [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).

## From v1 to v2

This repository starts from a snapshot of v1 (tag `v1.0`): my own Python
collectors, PostgreSQL and a Chart.js dashboard. Its development history is not
published. v1 still runs next to v2 in the same stack, on `127.0.0.1:8000` only.

| Problem in v1 | How v2 solves it |
|---|---|
| Traffic was a lifetime byte counter that reset on reboot | Prometheus turns counters into bits per second, reboots included |
| An alert never resolved, so a second outage was not recorded | Alertmanager sends "firing" once and "resolved" once |
| Alerts only appeared on the dashboard | Telegram messages, and a dead man's switch for the stack itself |
| Devices were polled one after another | Prometheus scrapes every target on its own |
| The collector logged in to the Linux server with a password | `node_exporter` needs no login at all |
| Raw samples piled up in PostgreSQL | 30 days of retention in Prometheus |

<details>
<summary>v1 screenshots</summary>

**Dashboard:** summary counters, the device table and Chart.js charts. Traffic
is the ever-growing byte counter.

![v1 dashboard](docs/images/dashboard.png)

**Alerts:** real entries from a network outage that took every device
unreachable at once. None of them was ever marked resolved.

![v1 alerts table](docs/images/alerts.png)

</details>

## Security considerations

- **No addresses in public.** Every series carries the device name, not its
  address: anyone viewing Grafana can run any query. The public IP of the
  server, firewall rules and software versions are not published.
- **One way in for the web.** HTTPS reaches the server only from Cloudflare's
  address ranges. Admin access goes over WireGuard.
- **The Docker host is in a DMZ.** It sits on its own leg of the edge firewall,
  which denies forwarding by default. The routers answer SNMP to it alone.
- **Grafana is read-only for visitors.** Anonymous users are Viewers; the
  admin login is refused from outside and works only through an SSH tunnel.
- **Strict headers.** nginx sends a Content Security Policy; the site loads
  nothing from other domains.
- **Secrets stay out of git.** Required secrets have no defaults, `.env` is
  ignored, and gitleaks scans every commit and the whole history in CI.

## What I learned

- **Standard tools beat my own.** Prometheus and its exporters replaced my
  collectors: less code to keep alive, and a new question is a query, not a
  feature.
- **A public host belongs in a DMZ,** apart from the lab it watches.
- **Missing data is not a recovery.** When a device or its probe goes silent,
  its alerts must not report "resolved". The rules hold them, and unit tests in
  CI replay each outage minute by minute.
- **Someone has to watch the watcher.** Monitoring that stops says nothing, so
  silence itself has to raise an alert.
- **Measure before tuning.** Grafana's first load took minutes. Measuring
  showed a slow uplink, not a slow server; compression cut the download to a
  quarter.

## Next steps

- A small exporter of my own for RouterOS metrics that SNMP does not give.
- Monitor the new client VM behind CHR-3.
- Switch off v1 and remove PostgreSQL from the stack.

## Repository layout

| Path | What is there |
|---|---|
| [`monitoring/`](monitoring/) | Prometheus, alert rules with tests, Alertmanager, exporters, Grafana dashboards |
| [`landing/`](landing/) | The site at lab-edge.de (Flask) |
| [`app/`](app/) | v1: collectors, PostgreSQL schema, Chart.js dashboard |
| [`tests/`](tests/) | Unit tests for the v1 parsers, the dashboards and the site |
| [`docs/`](docs/) | Deployment guide, diagrams, screenshots |

## Network topology

The lab runs on one Hetzner bare-metal server under Proxmox VE. The diagrams
show the private addressing only.

![Layer 3 overview: subnets and gateways](docs/diagrams/homelab-l3.png)

More views, with draw.io sources, in [`docs/diagrams/`](docs/diagrams/):
[structure](docs/diagrams/homelab-structure.png) (roles, segments, the path
through Cloudflare, admin access over WireGuard) and
[layer 2](docs/diagrams/homelab-l2.png) (Proxmox bridges).

## License

[MIT](LICENSE)
