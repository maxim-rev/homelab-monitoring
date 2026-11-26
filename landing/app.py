"""The site at lab-edge.de: GET / (the page) and GET /api/status (the status page as JSON).

Run with gunicorn: gunicorn 'landing.app:create_app()'. Settings come from the environment (landing/config.py).
"""

import logging

from flask import Flask, jsonify, render_template

from landing.config import PublicDevice, Settings, load_settings
from landing.status import StatusService, iso_time

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")

# Everything the page loads comes from this site: no CDN, no web fonts, no inline script or style.
CONTENT_SECURITY_POLICY = (
    "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'self'; "
    "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)


def device_counts(devices: tuple[PublicDevice, ...]) -> str:
    """("router", "router", "linux") -> "2 routers · 1 Linux VM"."""
    routers = sum(d.kind == "router" for d in devices)
    linux = sum(d.kind == "linux" for d in devices)
    parts = []
    if routers:
        parts.append(f"{routers} router{'s' if routers != 1 else ''}")
    if linux:
        parts.append(f"{linux} Linux VM{'s' if linux != 1 else ''}")
    return " · ".join(parts)


def create_app(settings: Settings | None = None) -> Flask:
    settings = settings or load_settings()
    app = Flask(__name__)
    status = StatusService(
        settings.prometheus_url,
        settings.devices,
        timeout=settings.prometheus_timeout_seconds,
        cache_seconds=settings.status_cache_seconds,
    )
    links = {
        "source": settings.source_url,
        "dashboard": settings.dashboard_url,
        "github_profile": settings.github_profile_url,
    }
    counts = device_counts(settings.devices)

    @app.template_filter("clock")
    def clock(moment):
        return moment.strftime("%H:%M:%S UTC")

    app.add_template_filter(iso_time, "iso")

    @app.context_processor
    def page_context():
        return {"links": links, "device_counts": counts}

    @app.after_request
    def security_headers(response):
        response.headers["Content-Security-Policy"] = CONTENT_SECURITY_POLICY
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    @app.get("/")
    def index():
        return render_template("index.html", report=status.current())

    @app.get("/api/status")
    def api_status():
        response = jsonify(status.current().to_json())
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/health")
    def health():
        # The site itself; it answers even when Prometheus does not.
        return {"status": "ok"}

    return app
