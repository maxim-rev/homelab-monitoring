import os
import sys

# Add app/ to sys.path so collector.* imports resolve without installing the package
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))

# Dummy env vars required by config.py at import time (required=True fields).
# Must be set before any collector module is imported.
os.environ.setdefault("POSTGRES_PASSWORD", "test")
os.environ.setdefault("MIKROTIK_USERNAME", "test")
os.environ.setdefault("MIKROTIK_PASSWORD", "test")
os.environ.setdefault("LINUX_SSH_USERNAME", "test")
os.environ.setdefault("LINUX_SSH_PASSWORD", "test")

from collector.linux_collector import (
    _parse_cpu,
    _parse_disk,
    _parse_net,
    _parse_ram,
)
from collector.linux_collector import (
    _parse_uptime as linux_parse_uptime,
)
from collector.mikrotik_collector import _parse_uptime as mikrotik_parse_uptime

# --- MikroTik _parse_uptime ---


def test_mikrotik_uptime_full():
    assert mikrotik_parse_uptime("1w2d3h4m5s") == 604800 + 2 * 86400 + 3 * 3600 + 4 * 60 + 5


def test_mikrotik_uptime_seconds_only():
    assert mikrotik_parse_uptime("30s") == 30


def test_mikrotik_uptime_empty_string():
    assert mikrotik_parse_uptime("") == 0


# --- Linux _parse_cpu ---


def test_linux_cpu_decimal_idle():
    line = "%Cpu(s):  1.2 us,  0.3 sy,  0.0 ni, 97.1 id,  0.0 wa,  0.0 hi,  1.4 si"
    assert _parse_cpu(line) == 2.9


def test_linux_cpu_integer_idle():
    """Regression: an idle machine prints '100 id' with no decimal point.

    The original regex required a decimal separator, so this returned None and
    cpu_load was stored as null — silently, because the parser contract is to
    return None rather than raise.
    """
    line = "%Cpu(s):  0.0 us,  0.0 sy,  0.0 ni, 100 id,  0.0 wa,  0.0 hi,  0.0 si"
    assert _parse_cpu(line) == 0.0


def test_linux_cpu_comma_decimal():
    """Some locales print '97,1 id' rather than '97.1 id'."""
    line = "%Cpu(s):  1,2 us,  0,3 sy,  0,0 ni, 97,1 id,  0,0 wa"
    assert _parse_cpu(line) == 2.9


def test_linux_cpu_no_match():
    assert _parse_cpu("no cpu info here") is None


# --- Linux _parse_ram ---


def test_linux_ram_used():
    output = (
        "              total        used        free      shared  buff/cache   available\n"
        "Mem:           3951         312        2817          13         821        3385\n"
        "Swap:          2047           0        2047"
    )
    assert _parse_ram(output) == 312


# --- Linux _parse_uptime ---


def test_linux_uptime_fractional():
    assert linux_parse_uptime("12345.67 99999.00") == 12345


def test_linux_uptime_empty():
    assert linux_parse_uptime("") is None


# --- Linux _parse_net ---

_PROC_NET_DEV = (
    "Inter-|   Receive                                                |  Transmit\n"
    " face |bytes    packets errs drop fifo frame compressed multicast|bytes    packets errs drop fifo colls carrier compressed\n"
    "    lo:    1234     10    0    0    0     0          0         0     1234      10    0    0    0     0       0          0\n"
    "  eth0: 5000000  10000    0    0    0     0          0         0  2000000    5000    0    0    0     0       0          0\n"
)


def test_linux_net_eth0():
    result = _parse_net(_PROC_NET_DEV, "eth0")
    assert result == {"rx_bytes": 5000000, "tx_bytes": 2000000}


def test_linux_net_missing_iface():
    assert _parse_net(_PROC_NET_DEV, "ens18") is None


# --- Linux _parse_disk ---


def test_linux_disk_usage():
    output = "Filesystem      Size  Used Avail Use% Mounted on\n/dev/sda1        20G  5.2G   14G  28% /"
    assert _parse_disk(output) == 28.0


# --- MikroTik _parse_uptime, partial formats ---


def test_mikrotik_uptime_minutes_only():
    """RouterOS omits units that are zero, so partial strings are the norm."""
    assert mikrotik_parse_uptime("15m") == 900


def test_mikrotik_uptime_days_and_hours():
    assert mikrotik_parse_uptime("3d4h") == 3 * 86400 + 4 * 3600
