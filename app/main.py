"""Collector orchestrator — schedules periodic metric collection."""

import logging
import signal
import threading
import types

import schedule

import db
from collector import check_all_pings, collect_all_linux, collect_all_mikrotik
from config import settings

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

# Set by SIGTERM/SIGINT so the scheduling loop can finish and exit cleanly.
_shutdown = threading.Event()


def _request_shutdown(signum: int, _frame: types.FrameType | None) -> None:
    logger.info("Received %s — finishing current cycle and shutting down", signal.Signals(signum).name)
    _shutdown.set()


def collect_all() -> None:
    """Run all collectors with per-collector error isolation."""
    logger.info("=== Collection cycle START ===")

    # MikroTik
    try:
        results = collect_all_mikrotik()
        ok = sum(1 for r in results if r["success"])
        logger.info("MikroTik: %d/%d devices OK", ok, len(results))
    except Exception:
        logger.exception("MikroTik collector crashed")

    # Linux
    try:
        results = collect_all_linux()
        ok = sum(1 for r in results if r["success"])
        logger.info("Linux: %d/%d devices OK", ok, len(results))
    except Exception:
        logger.exception("Linux collector crashed")

    # Ping
    try:
        results = check_all_pings()
        ok = sum(1 for r in results if r["success"])
        logger.info("Ping: %d/%d devices OK", ok, len(results))
    except Exception:
        logger.exception("Ping checker crashed")

    logger.info("=== Collection cycle END ===")


def main() -> None:
    # This process runs as PID 1 in its container. The kernel ignores signals
    # whose disposition is the default for PID 1, and Python installs no
    # SIGTERM handler of its own — so without these two lines `docker compose
    # stop` waits ten seconds and then SIGKILLs the collector, which is how it
    # ends up with exit code 137 and can be killed mid-write.
    signal.signal(signal.SIGTERM, _request_shutdown)
    signal.signal(signal.SIGINT, _request_shutdown)

    logger.info("Collector starting...")
    db.init_db()
    logger.info("Database initialized")

    # Initial collection pass
    logger.info("Running initial collection...")
    collect_all()

    # Schedule recurring collection
    interval = settings.collect_interval_minutes
    schedule.every(interval).minutes.do(collect_all)
    logger.info("Scheduled every %d minutes", interval)

    while not _shutdown.is_set():
        schedule.run_pending()
        # Wait on the event rather than sleeping: a shutdown signal is acted on
        # at once instead of after the remainder of the second.
        _shutdown.wait(timeout=1)

    logger.info("Collector stopped")
    db.close_pool()


if __name__ == "__main__":
    main()
