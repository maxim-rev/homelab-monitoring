"""Behaviour of the site (landing/): GET / and GET /api/status, as a browser sees them.

A small local HTTP server stands in for Prometheus and answers the instant-query API
(/api/v1/query) with whatever the test put into it.
"""

import json
import os
import re
import socket
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import pytest

# The repository root, so `landing` imports as a package (app/ has its own app.py and config.py).
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from landing.app import create_app
from landing.config import PublicDevice, Settings

DEVICES = ["CHR-1", "CHR-2", "CHR-3", "linux-vm"]


class FakePrometheus:
    """Answers instant queries by the metric they ask for. `None` in a dict: no series for that device."""

    def __init__(self):
        self.success = {}  # probe_success, the current answer to ping
        self.availability = {}  # avg_over_time(probe_success[30d])
        self.rtt = {}  # probe_icmp_duration_seconds{phase="rtt"}
        self.extra = []  # series of devices that are not on the public list
        self.failing = False  # answer HTTP 500
        self.malformed = False  # answer "success" without the data the site reads
        self.queries = []

    def all_up(self):
        for name in DEVICES:
            self.success[name] = 1
            self.availability[name] = 1
            self.rtt[name] = 0.0008

    def answer(self, query):
        self.queries.append(query)
        if self.malformed:
            return {"status": "success", "data": {"resultType": "vector"}}
        if "avg_over_time" in query:
            values = self.availability
        elif "probe_icmp_duration_seconds" in query:
            values = self.rtt
        elif "probe_success" in query:
            values = self.success
        else:
            values = {}
        result = [
            {"metric": {"job": "icmp", "instance": name}, "value": [1764158400.0, str(value)]}
            for name, value in values.items()
            if value is not None
        ]
        result += [{"metric": {"job": "icmp", "instance": name}, "value": [1764158400.0, "1"]} for name in self.extra]
        return {"status": "success", "data": {"resultType": "vector", "result": result}}


@pytest.fixture
def prometheus():
    fake = FakePrometheus()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            url = urlparse(self.path)
            if fake.failing or url.path != "/api/v1/query":
                self.send_response(500)
                self.end_headers()
                return
            body = json.dumps(fake.answer(parse_qs(url.query)["query"][0])).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    fake.url = f"http://127.0.0.1:{server.server_address[1]}"
    yield fake
    server.shutdown()
    server.server_close()


def make_client(prometheus_url, **links):
    settings = Settings(prometheus_url=prometheus_url, status_cache_seconds=0, **links)
    return create_app(settings).test_client()


def page(client):
    response = client.get("/")
    assert response.status_code == 200
    return response.get_data(as_text=True)


def row_text(html, name):
    """The visible text of one device's row, whitespace collapsed."""
    match = re.search(rf'<tr[^>]*data-device="{re.escape(name)}"[^>]*>(.*?)</tr>', html, re.S)
    assert match, f"no row for {name}"
    return " ".join(re.sub(r"<[^>]+>", " ", match.group(1)).split())


def test_page_shows_every_public_device_as_up(prometheus):
    prometheus.all_up()
    html = page(make_client(prometheus.url))
    for name in DEVICES:
        assert f'data-device="{name}"' in html
    assert html.count("● UP") == 4


def test_row_shows_state_availability_and_latency(prometheus):
    prometheus.all_up()
    prometheus.availability["CHR-1"] = 0.99987  # cut, not rounded up: 99.99 % would claim more than was measured
    prometheus.rtt["CHR-2"] = 0.0014
    prometheus.success["CHR-3"] = 0
    prometheus.availability["CHR-3"] = 0.972
    prometheus.rtt["CHR-3"] = 0  # blackbox reports 0 when nothing answered
    prometheus.success["linux-vm"] = None  # no probe series: the monitoring cannot tell
    html = page(make_client(prometheus.url))

    assert row_text(html, "CHR-1") == "CHR-1 ● UP 99.98 % 0.8 ms"
    assert row_text(html, "CHR-2") == "CHR-2 ● UP 100.00 % 1.4 ms"
    assert row_text(html, "CHR-3") == "CHR-3 ● DOWN 97.20 % —"
    assert row_text(html, "linux-vm") == "linux-vm ● UNKNOWN 100.00 % —"


def closed_port_url():
    """An address where nothing listens: a Prometheus that is stopped."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    return f"http://127.0.0.1:{port}"


def visible_text(html):
    return " ".join(re.sub(r"<[^>]+>", " ", html).split())


def test_page_opens_with_every_device_unknown_when_prometheus_is_stopped():
    html = page(make_client(closed_port_url()))
    for name in DEVICES:
        assert row_text(html, name) == f"{name} ● UNKNOWN — —"
    assert "Monitoring unreachable · no successful update since the site started" in visible_text(html)


def test_failed_ask_shows_the_time_of_the_last_successful_update(prometheus):
    prometheus.all_up()
    client = make_client(prometheus.url)
    updated = re.search(r"Updated (\d\d:\d\d:\d\d UTC)", visible_text(page(client)))
    assert updated

    prometheus.failing = True
    text = visible_text(page(client))
    assert f"Monitoring unreachable · last successful update {updated.group(1)}" in text
    assert text.count("● UNKNOWN") == 4


def test_api_status_gives_the_rows_of_the_page(prometheus):
    prometheus.all_up()
    prometheus.success["CHR-3"] = 0
    prometheus.availability["CHR-3"] = 0.5
    client = make_client(prometheus.url)

    response = client.get("/api/status")
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    body = response.get_json()
    assert body["reachable"] is True
    assert body["last_success_at"] == body["checked_at"]
    assert body["devices"] == [
        {"name": "CHR-1", "state": "up", "availability": "100.00 %", "latency": "0.8 ms"},
        {"name": "CHR-2", "state": "up", "availability": "100.00 %", "latency": "0.8 ms"},
        {"name": "CHR-3", "state": "down", "availability": "50.00 %", "latency": "—"},
        {"name": "linux-vm", "state": "up", "availability": "100.00 %", "latency": "0.8 ms"},
    ]

    prometheus.failing = True
    failed = client.get("/api/status").get_json()
    assert failed["reachable"] is False
    assert failed["last_success_at"] == body["checked_at"]
    assert {d["state"] for d in failed["devices"]} == {"unknown"}


def test_devices_off_the_public_list_are_not_shown(prometheus):
    prometheus.all_up()
    prometheus.extra = ["CHR-FW", "blackbox-exporter", "prometheus"]
    client = make_client(prometheus.url)
    assert re.findall(r'data-device="([^"]+)"', page(client)) == DEVICES
    assert [d["name"] for d in client.get("/api/status").get_json()["devices"]] == DEVICES
    assert "CHR-FW" not in page(client)


def test_hero_counts_the_devices_of_the_public_list(prometheus):
    devices = (
        PublicDevice("CHR-1", "router"),
        PublicDevice("CHR-2", "router"),
        PublicDevice("linux-vm", "linux"),
        PublicDevice("client-vm", "linux"),
    )
    settings = Settings(prometheus_url=prometheus.url, status_cache_seconds=0, devices=devices)
    html = create_app(settings).test_client().get("/").get_data(as_text=True)
    assert "2 routers · 2 Linux VMs" in visible_text(html)


def test_links_show_only_when_their_address_is_set(prometheus):
    prometheus.all_up()
    bare = visible_text(page(make_client(prometheus.url)))
    for label in ("[source on github]", "[live dashboard]", "[github]"):
        assert label not in bare

    html = page(
        make_client(
            prometheus.url,
            source_url="https://github.com/example/network-monitor",
            dashboard_url="/grafana/",
            github_profile_url="https://github.com/example",
        )
    )
    assert re.search(r'<a [^>]*href="https://github.com/example/network-monitor"[^>]*>\[source on github\]</a>', html)
    assert re.search(r'<a [^>]*href="/grafana/"[^>]*>\[live dashboard\]</a>', html)
    assert re.search(r'<a [^>]*href="https://github.com/example"[^>]*>\[github\]</a>', html)


def test_page_loads_nothing_from_a_foreign_domain(prometheus):
    prometheus.all_up()
    client = make_client(prometheus.url, dashboard_url="/grafana/", source_url="https://github.com/example/repo")
    response = client.get("/")
    # The browser refuses anything not from this site, whatever a later change to the page adds.
    assert "default-src 'self'" in response.headers["Content-Security-Policy"]
    html = response.get_data(as_text=True)
    loaded = re.findall(r'<(?:script|link|img|iframe|source)\b[^>]*\b(?:src|href)="([^"]*)"', html)
    assert loaded, "the page loads its own stylesheet and script"
    for url in loaded:
        assert url.startswith("/") and not url.startswith("//"), url
    for url in loaded:
        asset = client.get(url)
        assert asset.status_code == 200, url
        # An SVG's xmlns is a name, not a request.
        text = re.sub(r'xmlns(:\w+)?="[^"]*"', "", asset.get_data(as_text=True))
        assert not re.search(r"https?://|url\(\s*['\"]?//|@import", text), url


def test_page_shows_no_address_port_or_version(prometheus):
    prometheus.all_up()
    html = page(make_client(prometheus.url, dashboard_url="/grafana/", github_profile_url="https://github.com/example"))
    # Measured numbers (uptime, latency) and times are allowed; everything else must hold no x.y or :port.
    rest = re.sub(r"<tbody>.*?</tbody>|<time\b.*?</time>|\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", "", html, flags=re.S)
    assert not re.search(r"\d+\.\d+", rest), re.search(r".{30}\d+\.\d+.{30}", rest, re.S)
    assert not re.search(r":\d{2,5}\b", rest), re.search(r".{30}:\d{2,5}\b.{10}", rest, re.S)
    assert "prometheus:" not in html.lower()


def test_page_opens_with_every_device_unknown_when_prometheus_answers_nonsense(prometheus):
    prometheus.malformed = True
    text = visible_text(page(make_client(prometheus.url)))
    assert text.count("● UNKNOWN") == 4
    assert "Monitoring unreachable" in text
