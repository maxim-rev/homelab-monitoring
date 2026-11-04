"""Linux host collector via SSH (paramiko)."""

import logging
import os
import re
from typing import Any

import paramiko

import db
from config import DeviceConfig, settings

logger = logging.getLogger(__name__)


def _ssh_exec(client: paramiko.SSHClient, cmd: str) -> str:
    """Execute a command over SSH and return stripped stdout."""
    _, stdout, stderr = client.exec_command(cmd, timeout=15)
    out = stdout.read().decode("utf-8", errors="replace").strip()
    err = stderr.read().decode("utf-8", errors="replace").strip()
    if err:
        logger.debug("stderr from '%s': %s", cmd, err)
    return out


_host_key_warning_logged = False


def _apply_host_key_policy(client: paramiko.SSHClient) -> None:
    """Decide how an unknown SSH host key is treated.

    Strict (the default) is the safe setting: an unknown or changed host key
    aborts the connection instead of being trusted silently. Accepting any key
    means a machine on the path between the collector and the target can
    present its own key, terminate the session and read the SSH credentials in
    clear — which is exactly what host-key verification exists to prevent.
    """
    global _host_key_warning_logged

    if not settings.linux_ssh_strict_host_key:
        if not _host_key_warning_logged:
            logger.warning(
                "LINUX_SSH_STRICT_HOST_KEY is off — unknown SSH host keys are "
                "accepted without verification. Acceptable for a first "
                "connection only; do not leave this off."
            )
            _host_key_warning_logged = True
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        return

    client.load_system_host_keys()
    known_hosts = settings.linux_ssh_known_hosts
    if known_hosts:
        if os.path.isdir(known_hosts):
            # Docker creates a directory at a bind-mount source that does not
            # exist on the host. Without this message the symptom is an
            # unexplained host-key rejection.
            logger.error(
                "%s is a directory, not a file. Docker created it because the "
                "bind-mount source was missing. Remove it, then run: "
                "ssh-keyscan <host> > known_hosts",
                known_hosts,
            )
        elif os.path.isfile(known_hosts):
            client.load_host_keys(known_hosts)
        else:
            logger.warning(
                "%s does not exist — only the system host keys are loaded. "
                "Generate it with: ssh-keyscan <host> > known_hosts",
                known_hosts,
            )
    client.set_missing_host_key_policy(paramiko.RejectPolicy())


def _connect(device: DeviceConfig) -> paramiko.SSHClient:
    """Open SSH connection to a Linux device."""
    client = paramiko.SSHClient()
    _apply_host_key_policy(client)
    client.connect(
        hostname=device.host,
        port=device.port,
        username=settings.linux_ssh_username,
        password=settings.linux_ssh_password,
        timeout=10,
        allow_agent=False,
        look_for_keys=False,
    )
    return client


def _parse_cpu(output: str) -> float | None:
    """Parse CPU usage from 'top -bn1 | grep Cpu(s)' output (idle percentage → used %)."""
    # top -bn1 | grep 'Cpu(s)' → %Cpu(s):  1.2 us,  0.3 sy, ... 97.1 id, ...
    # Handle both decimal (97.1 id) and integer (100 id) formats
    match = re.search(r"(\d+[\.,]?\d*)\s+id", output)
    if match:
        idle = float(match.group(1).replace(",", "."))
        return round(100.0 - idle, 1)
    return None


def _parse_ram(output: str) -> int | None:
    """Parse used RAM in MB from 'free -m' output.

    Expected line: Mem:  total  used  free  shared  buff/cache  available
    """
    for line in output.splitlines():
        if line.startswith("Mem:"):
            parts = line.split()
            if len(parts) >= 3:
                try:
                    return int(parts[2])
                except ValueError:
                    pass
    return None


def _parse_disk(output: str) -> float | None:
    """Parse disk usage percentage from 'df -h /' output.

    Expected: /dev/sda1  20G  5.2G  14G  28%  /
    """
    for line in output.splitlines():
        if line.startswith("/"):
            match = re.search(r"(\d+)%", line)
            if match:
                return float(match.group(1))
    return None


def _parse_uptime(output: str) -> int | None:
    """Parse uptime seconds from /proc/uptime (first field)."""
    parts = output.split()
    if parts:
        try:
            return int(float(parts[0]))
        except ValueError:
            pass
    return None


def _parse_net(output: str, iface: str = "eth0") -> dict[str, int] | None:
    """Parse rx/tx bytes from /proc/net/dev for given interface."""
    for line in output.splitlines():
        line = line.strip()
        if line.startswith(f"{iface}:"):
            parts = line.split()
            if len(parts) >= 10:
                try:
                    return {
                        "rx_bytes": int(parts[1]),
                        "tx_bytes": int(parts[9]),
                    }
                except (ValueError, IndexError):
                    pass
    return None


def collect_device(device: DeviceConfig) -> dict[str, Any]:
    """Collect metrics from a single Linux host.

    Returns dict with keys: success, device_name, error (if failed),
    cpu_load, ram_used_mb, uptime_seconds, disk_usage_pct, network.
    """
    result: dict[str, Any] = {"success": False, "device_name": device.name}

    try:
        client = _connect(device)
    except Exception as exc:
        msg = f"SSH connection failed to {device.name} ({device.host}:{device.port}): {exc}"
        logger.error(msg)
        result["error"] = msg
        return result

    try:
        # CPU
        cpu_out = _ssh_exec(client, "top -bn1 | grep 'Cpu(s)'")
        result["cpu_load"] = _parse_cpu(cpu_out)

        # RAM
        ram_out = _ssh_exec(client, "free -m")
        result["ram_used_mb"] = _parse_ram(ram_out)

        # Uptime
        uptime_out = _ssh_exec(client, "cat /proc/uptime")
        result["uptime_seconds"] = _parse_uptime(uptime_out)

        # Disk
        disk_out = _ssh_exec(client, "df -h /")
        result["disk_usage_pct"] = _parse_disk(disk_out)

        # Network (try common interface names)
        net_out = _ssh_exec(client, "cat /proc/net/dev")
        net_data = None
        for iface_name in ("eth0", "ens18", "ens3", "enp0s3"):
            net_data = _parse_net(net_out, iface_name)
            if net_data:
                result["network"] = {**net_data, "interface_name": iface_name}
                break

        result["success"] = True
    except Exception as exc:
        msg = f"Command error on {device.name}: {exc}"
        logger.error(msg)
        result["error"] = msg
    finally:
        try:
            client.close()
        except Exception:  # noqa: BLE001 - closing a broken handle is not a failure worth raising
            logger.debug("Ignoring error while closing SSH client for %s", device.name, exc_info=True)

    return result


def save_metrics(device: DeviceConfig, data: dict[str, Any]) -> None:
    """Persist collected metrics into the database."""
    device_id = db.upsert_device(device.name, device.type, device.host)

    # System-level metric
    db.insert_metric(
        device_id,
        {
            "cpu_load": data.get("cpu_load"),
            "ram_used_mb": data.get("ram_used_mb"),
            "uptime_seconds": data.get("uptime_seconds"),
            "disk_used_pct": data.get("disk_usage_pct"),
        },
    )

    # Network interface metric (separate row)
    net = data.get("network")
    if net:
        db.insert_metric(
            device_id,
            {
                "interface_name": net["interface_name"],
                "rx_bytes": net["rx_bytes"],
                "tx_bytes": net["tx_bytes"],
            },
        )


def collect_all_linux() -> list[dict[str, Any]]:
    """Collect metrics from all enabled Linux devices.

    Returns list of result dicts (one per device).
    """
    results = []
    linux_devices = [d for d in settings.devices if d.type == "linux" and d.enabled]

    for device in linux_devices:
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
