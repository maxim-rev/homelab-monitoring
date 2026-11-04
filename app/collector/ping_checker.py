"""Ping checker — ICMP reachability and latency measurement."""

import logging
import platform
import subprocess
from typing import Any

import db
from config import DeviceConfig, settings

logger = logging.getLogger(__name__)


def _ping(host: str, count: int = 3, timeout: int = 5) -> float | None:
    """Ping a host and return average latency in ms, or None if unreachable."""
    system = platform.system().lower()

    if system == "windows":
        cmd = ["ping", "-n", str(count), "-w", str(timeout * 1000), host]
    else:
        cmd = ["ping", "-c", str(count), "-W", str(timeout), host]

    try:
        # S603: argv is a list (no shell) and `host` comes from config.py, which
        # is loaded from the environment at startup — never from a request.
        result = subprocess.run(  # noqa: S603
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout * count + 5,
        )

        if result.returncode != 0:
            return None

        output = result.stdout

        # Linux: rtt min/avg/max/mdev = 0.123/0.456/0.789/0.012 ms
        if "avg" in output:
            for line in output.splitlines():
                if "avg" in line and "/" in line:
                    parts = line.split("=")
                    if len(parts) >= 2:
                        values = parts[-1].strip().split("/")
                        if len(values) >= 2:
                            return round(float(values[1]), 2)

        # Windows: Average = 12ms
        if "Average" in output or "Moyenne" in output:
            for line in output.splitlines():
                if "Average" in line or "Moyenne" in line:
                    val = line.split("=")[-1].strip().replace("ms", "").strip()
                    try:
                        return round(float(val), 2)
                    except ValueError:
                        pass

    except subprocess.TimeoutExpired:
        logger.warning("Ping timeout for %s", host)
    except Exception as exc:
        logger.error("Ping error for %s: %s", host, exc)

    return None


def check_device(device: DeviceConfig) -> dict[str, Any]:
    """Ping a single device. Returns dict with success, device_name, ping_ms."""
    result: dict[str, Any] = {
        "success": False,
        "device_name": device.name,
        "ping_ms": None,
    }

    latency = _ping(device.host)

    if latency is not None:
        result["success"] = True
        result["ping_ms"] = latency
    else:
        result["error"] = f"Host unreachable: {device.name} ({device.host})"
        logger.warning(result["error"])

    return result


def save_ping(device: DeviceConfig, data: dict[str, Any]) -> None:
    """Persist ping result into the database."""
    device_id = db.upsert_device(device.name, device.type, device.host)
    db.insert_metric(device_id, {"ping_ms": data["ping_ms"]})


def check_all_pings() -> list[dict[str, Any]]:
    """Ping all enabled devices and store results.

    Returns list of result dicts (one per device).
    """
    results = []

    enabled_devices = [d for d in settings.devices if d.enabled]

    for device in enabled_devices:
        logger.info("Pinging %s (%s)", device.name, device.host)
        data = check_device(device)

        if data["success"]:
            try:
                save_ping(device, data)
                logger.info("Ping %s: %.2f ms", device.name, data["ping_ms"])
            except Exception as exc:
                msg = f"DB write failed for ping {device.name}: {exc}"
                logger.error(msg)
                data["error"] = msg
        else:
            try:
                device_id = db.upsert_device(device.name, device.type, device.host)
                db.insert_alert(device_id, "warning", data.get("error", "Ping failed"))
            except Exception:
                logger.exception("Failed to write ping alert for %s", device.name)

        results.append(data)

    return results
