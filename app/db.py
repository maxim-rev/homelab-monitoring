import atexit
import logging
import threading
from collections.abc import Mapping
from typing import Any

import psycopg2
from psycopg2.extras import RealDictCursor
from psycopg2.pool import ThreadedConnectionPool

from config import settings

logger = logging.getLogger(__name__)

# A connection is borrowed from this pool and given back; it is not opened and
# torn down per query. Every dashboard request runs several queries, and each
# TCP connect plus PostgreSQL authentication costs more than the query itself.
_pool: ThreadedConnectionPool | None = None
_pool_lock = threading.Lock()


def _get_pool() -> ThreadedConnectionPool:
    """Create the pool on first use. Safe to call from several threads."""
    global _pool
    if _pool is None:
        with _pool_lock:
            if _pool is None:
                _pool = ThreadedConnectionPool(
                    minconn=settings.postgres.pool_min,
                    maxconn=settings.postgres.pool_max,
                    host=settings.postgres.host,
                    port=settings.postgres.port,
                    database=settings.postgres.db,
                    user=settings.postgres.user,
                    password=settings.postgres.password,
                    cursor_factory=RealDictCursor,
                )
    return _pool


def get_connection():
    """Borrow a connection. The caller must pass it to release_connection()."""
    return _get_pool().getconn()


def release_connection(conn) -> None:
    """Give a connection back to the pool.

    A connection left in a failed transaction would poison the next borrower,
    so it is rolled back on the way in. This replaces conn.close(): closing a
    pooled connection removes it from the pool for good.
    """
    if conn is None:
        return
    try:
        if not conn.closed:
            conn.rollback()
    except psycopg2.Error:
        # The connection is already unusable; the pool discards it on putconn.
        logger.debug("Rollback failed while returning a connection", exc_info=True)
    _get_pool().putconn(conn)


def close_pool() -> None:
    """Close every pooled connection. Called at interpreter exit."""
    global _pool
    with _pool_lock:
        if _pool is not None:
            _pool.closeall()
            _pool = None


atexit.register(close_pool)


def ping() -> None:
    """Raise if PostgreSQL is not answering. Used by the /health endpoint."""
    conn = get_connection()
    cur = conn.cursor()
    try:
        cur.execute("SELECT 1")
        cur.fetchone()
    finally:
        cur.close()
        release_connection(conn)


def init_db():
    conn = get_connection()
    cur = conn.cursor()
    try:
        # Drop stale composite types left by failed CREATE TABLE attempts
        for type_name in ("devices", "metrics", "alerts"):
            cur.execute(
                """
                DO $$ BEGIN
                    IF EXISTS (SELECT 1 FROM pg_type t
                               JOIN pg_namespace n ON t.typnamespace = n.oid
                               WHERE t.typname = %s AND n.nspname = 'public'
                                 AND t.typtype = 'c'
                                 AND NOT EXISTS (
                                     SELECT 1 FROM pg_class c
                                     WHERE c.relname = %s AND c.relnamespace = n.oid
                                       AND c.relkind IN ('r','p')
                                 ))
                    THEN
                        EXECUTE format('DROP TYPE public.%%I', %s);
                    END IF;
                END $$;
            """,
                (type_name, type_name, type_name),
            )

        cur.execute("""
            CREATE TABLE IF NOT EXISTS devices (
                id        SERIAL PRIMARY KEY,
                name      VARCHAR(50) UNIQUE NOT NULL,
                type      VARCHAR(20) NOT NULL,
                ip        VARCHAR(50) NOT NULL,
                last_seen TIMESTAMP
            )
        """)

        cur.execute("""
            CREATE TABLE IF NOT EXISTS metrics (
                id             SERIAL PRIMARY KEY,
                device_id      INT REFERENCES devices(id),
                collected_at   TIMESTAMP DEFAULT NOW(),
                cpu_load       FLOAT,
                ram_used_mb    INT,
                uptime_seconds BIGINT,
                disk_used_pct  FLOAT,
                interface_name VARCHAR(50),
                rx_bytes       BIGINT,
                tx_bytes       BIGINT,
                ping_ms        FLOAT
            )
        """)

        cur.execute("""
            CREATE TABLE IF NOT EXISTS alerts (
                id         SERIAL PRIMARY KEY,
                device_id  INT REFERENCES devices(id),
                created_at TIMESTAMP DEFAULT NOW(),
                severity   VARCHAR(10),
                message    TEXT,
                resolved   BOOLEAN DEFAULT FALSE
            )
        """)

        cur.execute("""
            CREATE INDEX IF NOT EXISTS idx_metrics_device_collected_at
            ON metrics(device_id, collected_at DESC)
        """)

        cur.execute("""
            CREATE INDEX IF NOT EXISTS idx_alerts_resolved_created_at
            ON alerts(resolved, created_at DESC)
        """)

        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()
        release_connection(conn)


def _extract_returning_id(row: Any) -> int:
    if row is None:
        raise RuntimeError("Failed to get id from RETURNING clause")

    if isinstance(row, Mapping):
        return int(row["id"])

    if isinstance(row, tuple) and len(row) > 0:
        return int(row[0])

    raise RuntimeError(f"Unexpected row type for RETURNING id: {type(row)!r}")


def upsert_device(name: str, device_type: str, ip: str) -> int:
    conn = get_connection()
    cur = conn.cursor()
    try:
        cur.execute(
            """
            INSERT INTO devices (name, type, ip, last_seen)
            VALUES (%s, %s, %s, NOW())
            ON CONFLICT (name)
            DO UPDATE SET last_seen = NOW(), ip = EXCLUDED.ip
            RETURNING id
        """,
            (name, device_type, ip),
        )

        row = cur.fetchone()
        device_id = _extract_returning_id(row)

        conn.commit()
        return device_id
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()
        release_connection(conn)


def insert_metric(device_id: int, data: Mapping[str, Any]) -> None:
    conn = get_connection()
    cur = conn.cursor()
    try:
        cur.execute(
            """
            INSERT INTO metrics (
                device_id, cpu_load, ram_used_mb, uptime_seconds, disk_used_pct,
                interface_name, rx_bytes, tx_bytes, ping_ms
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
            (
                device_id,
                data.get("cpu_load"),
                data.get("ram_used_mb"),
                data.get("uptime_seconds"),
                data.get("disk_used_pct"),
                data.get("interface_name"),
                data.get("rx_bytes"),
                data.get("tx_bytes"),
                data.get("ping_ms"),
            ),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()
        release_connection(conn)


def insert_alert(
    device_id: int | None,
    severity: str,
    message: str,
    resolved: bool = False,
) -> None:
    conn = get_connection()
    cur = conn.cursor()
    try:
        cur.execute(
            """
            INSERT INTO alerts (device_id, severity, message, resolved)
            SELECT %s, %s, %s, %s
            WHERE NOT EXISTS (
                SELECT 1 FROM alerts
                WHERE resolved = FALSE
                  AND severity = %s
                  AND message = %s
                  AND (
                      (device_id IS NULL AND %s IS NULL)
                      OR device_id = %s
                  )
            )
        """,
            (device_id, severity, message, resolved, severity, message, device_id, device_id),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()
        release_connection(conn)


def get_latest_metrics():
    conn = get_connection()
    cur = conn.cursor()
    try:
        # Aggregate the latest value of each metric type per device.
        # System metrics (cpu, ram, uptime) come from one row,
        # ping from another, interfaces from yet others.
        cur.execute("""
            WITH latest_system AS (
                SELECT DISTINCT ON (m.device_id)
                       m.device_id, m.cpu_load, m.ram_used_mb,
                       m.uptime_seconds, m.disk_used_pct, m.collected_at
                FROM metrics m
                WHERE m.cpu_load IS NOT NULL
                   OR m.ram_used_mb IS NOT NULL
                   OR m.disk_used_pct IS NOT NULL
                ORDER BY m.device_id, m.collected_at DESC
            ),
            latest_ping AS (
                SELECT DISTINCT ON (m.device_id)
                       m.device_id, m.ping_ms, m.collected_at AS ping_at
                FROM metrics m
                WHERE m.ping_ms IS NOT NULL
                ORDER BY m.device_id, m.collected_at DESC
            ),
            latest_interfaces AS (
                SELECT m.device_id, m.interface_name,
                       m.rx_bytes, m.tx_bytes
                FROM metrics m
                WHERE m.interface_name IS NOT NULL
                  AND m.collected_at >= (
                      SELECT MAX(m2.collected_at) - INTERVAL '10 minutes'
                      FROM metrics m2
                      WHERE m2.device_id = m.device_id
                        AND m2.interface_name IS NOT NULL
                  )
                  AND (m.device_id, m.interface_name, m.collected_at) IN (
                      SELECT m3.device_id, m3.interface_name,
                             MAX(m3.collected_at)
                      FROM metrics m3
                      WHERE m3.interface_name IS NOT NULL
                      GROUP BY m3.device_id, m3.interface_name
                  )
            )
            -- system row per device
            SELECT d.name, d.ip, d.type, d.last_seen,
                   s.cpu_load, s.ram_used_mb, s.uptime_seconds, s.disk_used_pct,
                   p.ping_ms,
                   NULL::VARCHAR AS interface_name,
                   NULL::BIGINT  AS rx_bytes,
                   NULL::BIGINT  AS tx_bytes,
                   GREATEST(s.collected_at, p.ping_at) AS collected_at
            FROM devices d
            LEFT JOIN latest_system s ON s.device_id = d.id
            LEFT JOIN latest_ping   p ON p.device_id = d.id

            UNION ALL

            -- interface rows
            SELECT d.name, d.ip, d.type, d.last_seen,
                   NULL, NULL, NULL, NULL, NULL,
                   i.interface_name, i.rx_bytes, i.tx_bytes, NULL
            FROM devices d
            JOIN latest_interfaces i ON i.device_id = d.id

            ORDER BY name, interface_name NULLS FIRST
        """)
        return cur.fetchall()
    finally:
        cur.close()
        release_connection(conn)


def get_active_alerts(limit: int = 100):
    conn = get_connection()
    cur = conn.cursor()
    try:
        cur.execute(
            """
            SELECT a.id, a.device_id, d.name AS device_name,
                   a.created_at, a.severity, a.message, a.resolved
            FROM alerts a
            LEFT JOIN devices d ON d.id = a.device_id
            WHERE a.resolved = FALSE
            ORDER BY a.created_at DESC
            LIMIT %s
        """,
            (limit,),
        )
        return cur.fetchall()
    finally:
        cur.close()
        release_connection(conn)


if __name__ == "__main__":
    # Manual smoke-test only — uses a distinct device name so it never
    # collides with the real devices defined in config.py.
    print("Ініціалізація бази...")
    init_db()
    print("Таблиці створені")

    device_id = upsert_device("smoke-test-device", "mikrotik", "10.0.3.1")
    print(f"Device ID: {device_id}")

    insert_metric(
        device_id,
        {
            "cpu_load": 15.5,
            "ram_used_mb": 128,
            "ping_ms": 1.2,
        },
    )
    print("Метрику записано")

    insert_alert(device_id, "warning", "Test alert from db.py")
    print("Алерт записано")

    rows = get_latest_metrics()
    for row in rows:
        print(dict(row))
