"""The status page: for each public device, whether it answers ping, asked from Prometheus."""

import json
import logging
import math
import threading
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import UTC, datetime

from landing.config import PublicDevice

logger = logging.getLogger(__name__)

# Reachability now: 1 when the last ping was answered, 0 when not, no series when the
# probe is missing (blackbox_exporter stopped), which the page shows as unknown.
STATE_QUERY = 'probe_success{job="icmp"}'
# Availability: the share of answered pings over the 30 days Prometheus keeps.
AVAILABILITY_QUERY = 'avg_over_time(probe_success{job="icmp"}[30d])'
# Round-trip time of the last ping, in seconds.
LATENCY_QUERY = 'probe_icmp_duration_seconds{job="icmp",phase="rtt"}'

NO_VALUE = "—"


class PrometheusUnavailable(Exception):
    """Prometheus could not be asked or gave no usable answer."""


@dataclass(frozen=True)
class DeviceStatus:
    name: str
    state: str  # up | down | unknown
    availability: str  # "99.98 %" or NO_VALUE
    latency: str  # "0.8 ms" or NO_VALUE

    @property
    def label(self) -> str:
        return f"● {self.state.upper()}"


def query_instant(base_url: str, promql: str, timeout: float) -> dict[str, float]:
    """Run an instant query and return {instance: value}."""
    url = f"{base_url}/api/v1/query?" + urllib.parse.urlencode({"query": promql})
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:  # noqa: S310 (URL scheme checked in Settings)
            body = json.load(response)
    except (OSError, ValueError) as exc:
        raise PrometheusUnavailable(str(exc)) from exc
    try:
        if body.get("status") != "success":
            raise PrometheusUnavailable(f"query failed: {body.get('error', 'no error text')}")
        return {sample["metric"].get("instance", ""): float(sample["value"][1]) for sample in body["data"]["result"]}
    except (AttributeError, KeyError, IndexError, TypeError, ValueError) as exc:
        # An answer in another shape (a proxy's error page as JSON, a changed API) is no answer.
        raise PrometheusUnavailable(f"unexpected answer: {exc!r}") from exc


def format_availability(share: float | None) -> str:
    """0.99987 -> "99.98 %". Cut, never rounded up: the page must not claim more than was measured."""
    if share is None or math.isnan(share):
        return NO_VALUE
    hundredths = math.floor(share * 10000 + 1e-6)  # 1e-6 absorbs float noise such as 0.9998 * 10000 = 9997.99...
    return f"{hundredths / 100:.2f} %"


def format_latency(seconds: float | None) -> str:
    if seconds is None or math.isnan(seconds):
        return NO_VALUE
    return f"{seconds * 1000:.1f} ms"


@dataclass(frozen=True)
class StatusReport:
    reachable: bool  # False: Prometheus could not be asked, every device is unknown
    rows: list[DeviceStatus]
    checked_at: datetime  # when Prometheus was asked (or tried)
    last_success_at: datetime | None  # the last time it answered, None if never since start

    def to_json(self) -> dict:
        return {
            "reachable": self.reachable,
            "checked_at": iso_time(self.checked_at),
            "last_success_at": iso_time(self.last_success_at),
            "devices": [
                {"name": r.name, "state": r.state, "availability": r.availability, "latency": r.latency}
                for r in self.rows
            ],
        }


def iso_time(moment: datetime | None) -> str | None:
    return moment.isoformat(timespec="seconds").replace("+00:00", "Z") if moment else None


class StatusService:
    """Asks Prometheus for the status page, at most once per cache period, and remembers the last success.

    The site is public and every open page polls; the cache keeps that from becoming a query per visitor.
    The memory is per process: gunicorn runs one worker (threads), so every visitor sees the same time.
    """

    def __init__(self, base_url: str, devices: tuple[PublicDevice, ...], timeout: float, cache_seconds: float):
        self._base_url = base_url
        self._devices = devices
        self._timeout = timeout
        self._cache_seconds = cache_seconds
        self._lock = threading.Lock()
        self._report: StatusReport | None = None
        self._asked_at = 0.0  # time.monotonic() of the last ask
        self._last_success_at: datetime | None = None

    def current(self) -> StatusReport:
        with self._lock:
            if self._report is not None and time.monotonic() - self._asked_at < self._cache_seconds:
                return self._report
            now = datetime.now(UTC)
            try:
                rows = read_status(self._base_url, self._devices, self._timeout)
                reachable = True
                self._last_success_at = now
            except PrometheusUnavailable as exc:
                # The reason stays in the log: it can name an internal address.
                logger.warning("Prometheus unavailable: %s", exc)
                rows = [DeviceStatus(d.name, "unknown", NO_VALUE, NO_VALUE) for d in self._devices]
                reachable = False
            self._report = StatusReport(reachable, rows, now, self._last_success_at)
            self._asked_at = time.monotonic()
            return self._report


def read_status(base_url: str, devices: tuple[PublicDevice, ...], timeout: float) -> list[DeviceStatus]:
    """Ask Prometheus for every public device. Raises PrometheusUnavailable if any query fails."""
    success = query_instant(base_url, STATE_QUERY, timeout)
    availability = query_instant(base_url, AVAILABILITY_QUERY, timeout)
    latency = query_instant(base_url, LATENCY_QUERY, timeout)
    rows = []
    for device in devices:
        value = success.get(device.name)
        state = "unknown" if value is None else ("up" if value == 1 else "down")
        rows.append(
            DeviceStatus(
                name=device.name,
                state=state,
                availability=format_availability(availability.get(device.name)),
                # A latency is shown only for an answered ping: blackbox reports 0 s for one that was not.
                latency=format_latency(latency.get(device.name)) if state == "up" else NO_VALUE,
            )
        )
    return rows
