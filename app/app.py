"""Flask web application — dashboard and API endpoints."""

import logging
from datetime import datetime
from typing import Any

from flask import Flask, jsonify, render_template

import db
from config import settings

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

app = Flask(__name__)


def _serialize_row(row: Any) -> dict:
    """Convert a RealDictRow to a JSON-safe dict."""
    d = dict(row)
    for k, v in d.items():
        if isinstance(v, datetime):
            d[k] = v.isoformat()
    return d


def _build_dashboard_data() -> dict:
    """Gather all data needed for the dashboard and API."""
    try:
        metrics = db.get_latest_metrics()
    except Exception:
        logger.exception("Failed to fetch metrics")
        metrics = []

    try:
        alerts = db.get_active_alerts()
    except Exception:
        logger.exception("Failed to fetch alerts")
        alerts = []

    # Group metrics by device
    devices: dict[str, dict] = {}
    for row in metrics:
        row_dict = _serialize_row(row)
        name = row_dict["name"]

        if name not in devices:
            devices[name] = {
                "name": name,
                "ip": row_dict["ip"],
                "type": row_dict["type"],
                "last_seen": row_dict.get("last_seen"),
                "cpu_load": None,
                "ram_used_mb": None,
                "uptime_seconds": None,
                "disk_used_pct": None,
                "ping_ms": None,
                "interfaces": [],
            }

        dev = devices[name]

        # System-level metrics (rows without interface_name)
        if not row_dict.get("interface_name"):
            if row_dict.get("cpu_load") is not None:
                dev["cpu_load"] = row_dict["cpu_load"]
            if row_dict.get("ram_used_mb") is not None:
                dev["ram_used_mb"] = row_dict["ram_used_mb"]
            if row_dict.get("uptime_seconds") is not None:
                dev["uptime_seconds"] = row_dict["uptime_seconds"]
            if row_dict.get("disk_used_pct") is not None:
                dev["disk_used_pct"] = row_dict["disk_used_pct"]
            if row_dict.get("ping_ms") is not None:
                dev["ping_ms"] = row_dict["ping_ms"]
        else:
            dev["interfaces"].append(
                {
                    "name": row_dict["interface_name"],
                    "rx_bytes": row_dict.get("rx_bytes"),
                    "tx_bytes": row_dict.get("tx_bytes"),
                }
            )

    # Find the most recent collected_at across all devices
    last_collected = None
    for dev in devices.values():
        if dev.get("last_seen") and (last_collected is None or dev["last_seen"] > last_collected):
            last_collected = dev["last_seen"]

    return {
        "devices": list(devices.values()),
        "alerts": [_serialize_row(a) for a in alerts],
        "last_collected": last_collected,
    }


@app.route("/")
def home():
    data = _build_dashboard_data()
    return render_template("index.html", **data)


@app.route("/api/metrics")
def api_metrics():
    data = _build_dashboard_data()
    return jsonify(data)


@app.route("/health")
def health():
    """Liveness plus a real dependency check.

    The dashboard renders even when PostgreSQL is down — _build_dashboard_data
    swallows the failure and shows an empty page — so "the site answers" is not
    evidence the application is healthy. This endpoint touches the database and
    answers 503 when it cannot, which is what a monitor or a container
    healthcheck should key on.
    """
    try:
        db.ping()
    except Exception:
        logger.exception("Health check failed: database unreachable")
        return jsonify({"status": "degraded", "database": "unreachable"}), 503
    return jsonify({"status": "ok", "database": "ok"}), 200


if __name__ == "__main__":
    app.run(
        host=settings.flask.host,
        port=settings.flask.port,
        debug=settings.flask.debug,
    )
