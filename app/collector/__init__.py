"""Collector package — MikroTik, Linux, Ping."""

from .linux_collector import collect_all_linux
from .mikrotik_collector import collect_all_mikrotik
from .ping_checker import check_all_pings

__all__ = ["collect_all_mikrotik", "collect_all_linux", "check_all_pings"]
