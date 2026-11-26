"""Settings of the site and the public device list.

The status page shows only the devices listed in PUBLIC_DEVICES, by name. Every other
series Prometheus holds (CHR-FW, the exporters, Prometheus itself) stays off the page.
"""

import os
from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class PublicDevice:
    name: str  # the `instance` label in Prometheus, which is the device name
    kind: Literal["router", "linux"]


PUBLIC_DEVICES: tuple[PublicDevice, ...] = (
    PublicDevice("CHR-1", "router"),
    PublicDevice("CHR-2", "router"),
    PublicDevice("CHR-3", "router"),
    PublicDevice("linux-vm", "linux"),
)


@dataclass(frozen=True)
class Settings:
    prometheus_url: str
    # Optional links; a button or link shows only when its address is set.
    source_url: str = ""  # SITE_SOURCE_URL: the public repository
    dashboard_url: str = ""  # SITE_DASHBOARD_URL: Grafana, e.g. /grafana/
    github_profile_url: str = ""  # SITE_GITHUB_PROFILE_URL: the footer link
    devices: tuple[PublicDevice, ...] = PUBLIC_DEVICES
    # The status is asked from Prometheus at most this often, however many visitors poll.
    status_cache_seconds: float = 10.0
    prometheus_timeout_seconds: float = 3.0

    def __post_init__(self):
        if not self.prometheus_url.startswith(("http://", "https://")):
            raise ValueError("PROMETHEUS_URL must start with http:// or https://")
        for field in ("source_url", "dashboard_url", "github_profile_url"):
            value = getattr(self, field)
            # A link is either https:// or a path on this site; anything else (javascript:, http://) is refused.
            if value and not (value.startswith("https://") or (value.startswith("/") and not value.startswith("//"))):
                raise ValueError(f"SITE_{field.upper()} must start with https:// or a single /")


def load_settings(environ=os.environ) -> Settings:
    """Read the settings from the environment. PROMETHEUS_URL is required."""
    url = environ.get("PROMETHEUS_URL", "").strip()
    if not url:
        raise RuntimeError("PROMETHEUS_URL is not set")
    return Settings(
        prometheus_url=url.rstrip("/"),
        source_url=environ.get("SITE_SOURCE_URL", "").strip(),
        dashboard_url=environ.get("SITE_DASHBOARD_URL", "").strip(),
        github_profile_url=environ.get("SITE_GITHUB_PROFILE_URL", "").strip(),
    )
