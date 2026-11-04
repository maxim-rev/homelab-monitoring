"""MikroTik RouterOS collector via API (librouteros)."""

import logging
from typing import Any

import librouteros
from librouteros.login import plain as login_plain

import db
from config import DeviceConfig, settings

logger = logging.getLogger(__name__)


def _parse_uptime(raw: str) -> int:
    """Convert RouterOS uptime string like '1w2d3h4m5s' to total seconds."""
    seconds = 0
    num = ""
    for ch in raw:
        if ch.isdigit():
            num += ch
        else:
            if num:
                val = int(num)
                if ch == "w":
                    seconds += val * 604800
                elif ch == "d":
                    seconds += val * 86400
                elif ch == "h":
                    seconds += val * 3600
                elif ch == "m":
                    seconds += val * 60
                elif ch == "s":
                    seconds += val
                num = ""
    return seconds


def _connect(device: DeviceConfig) -> librouteros.Api:
    """Open API connection to a MikroTik device."""
    return librouteros.connect(
        host=device.host,
        port=device.port,
        username=settings.mikrotik_username,
        password=settings.mikrotik_password,
        login_method=login_plain,
        timeout=10,
    )


def collect_device(device: DeviceConfig) -> dict[str, Any]:
    """Collect metrics from a single MikroTik device.

    Returns dict with keys: success, device_name, error (if failed),
    system (resource snapshot), interfaces (list of counters).
    """
    result: dict[str, Any] = {"success": False, "device_name": device.name}

    try:
        api = _connect(device)
    except Exception as exc:
        msg = f"Connection failed to {device.name} ({device.host}:{device.port}): {exc}"
        logger.error(msg)
        result["error"] = msg
        return result

    try:
        # --- system resources ---
        resources = list(api.path("/system/resource"))
        if resources:
            res = resources[0]
            result["system"] = {
                "cpu_load": int(res.get("cpu-load", 0)),
                "total_memory": int(res.get("total-memory", 0)),
                "free_memory": int(res.get("free-memory", 0)),
                "uptime": res.get("uptime", "0s"),
            }

        # --- interfaces ---
        interfaces = list(api.path("/interface"))
        result["interfaces"] = []
        for iface in interfaces:
            if iface.get("type") == "loopback":
                continue
            result["interfaces"].append(
                {
                    "name": iface.get("name", ""),
                    "rx_bytes": int(iface.get("rx-byte", 0)),
                    "tx_bytes": int(iface.get("tx-byte", 0)),
                    "running": iface.get("running", "false") == "true",
                }
            )

        result["success"] = True
    except Exception as exc:
        msg = f"API error on {device.name}: {exc}"
        logger.error(msg)
        result["error"] = msg
    finally:
        try:
            api.close()
        except Exception:  # noqa: BLE001 - closing a broken handle is not a failure worth raising
            logger.debug("Ignoring error while closing API session for %s", device.name, exc_info=True)

    return result


def save_metrics(device: DeviceConfig, data: dict[str, Any]) -> None:
    """Persist collected metrics into the database."""
    device_id = db.upsert_device(device.name, device.type, device.host)

    sys = data.get("system")
    if sys:
        total_mem = sys["total_memory"]
        free_mem = sys["free_memory"]
        ram_used_mb = (total_mem - free_mem) // (1024 * 1024) if total_mem else None
        uptime_seconds = _parse_uptime(sys["uptime"])

        db.insert_metric(
            device_id,
            {
                "cpu_load": sys["cpu_load"],
                "ram_used_mb": ram_used_mb,
                "uptime_seconds": uptime_seconds,
            },
        )

    for iface in data.get("interfaces", []):
        db.insert_metric(
            device_id,
            {
                "interface_name": iface["name"],
                "rx_bytes": iface["rx_bytes"],
                "tx_bytes": iface["tx_bytes"],
            },
        )


def collect_all_mikrotik() -> list[dict[str, Any]]:
    """Collect metrics from all enabled MikroTik devices.

    Returns list of result dicts (one per device).
    """
    results = []
    mikrotik_devices = [d for d in settings.devices if d.type == "mikrotik" and d.enabled]

    for device in mikrotik_devices:
        logger.info("Collecting from %s (%s)", device.name, device.host)
        data = collect_device(device)

        if data["success"]:
            try:
                save_metrics(device, data)
                logger.info("Metrics saved for %s", device.name)
            except Exception as exc:
                msg = f"DB write failed for {device.name}: {exc}"
                logger.error(msg)
                data["error"] = msg
                try:
                    device_id = db.upsert_device(device.name, device.type, device.host)
                    db.insert_alert(device_id, "error", msg)
                except Exception:
                    logger.exception("Failed to write alert for %s", device.name)
        else:
            try:
                device_id = db.upsert_device(device.name, device.type, device.host)
                db.insert_alert(device_id, "error", data.get("error", "Unknown error"))
            except Exception:
                logger.exception("Failed to write alert for %s", device.name)

        results.append(data)

    return results
