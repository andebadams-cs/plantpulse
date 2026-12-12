"""Postgres access for the history store.

* App functions (ingest, query, replay) authenticate with short-lived **IAM
  database auth tokens** — no long-lived password in their environment.
  Token generation is a local SigV4 signature, so it needs no network path to
  the RDS API (important: the Lambdas run in private subnets without NAT).
* TLS is mandatory and verified against the RDS CA bundle shipped in the
  deployment package. If the bundle is missing we fail closed.
"""

from __future__ import annotations

import datetime as dt
import os
import ssl
from collections.abc import Sequence
from pathlib import Path

import pg8000.dbapi

from plantpulse.models import Reading

CA_BUNDLE = Path(__file__).parent / "certs" / "rds-global-bundle.pem"

_conn: pg8000.dbapi.Connection | None = None

INSERT_SQL = """
INSERT INTO readings (sensor_id, site, ts, seq, temperature_c, vibration_mm_s)
SELECT u.sensor_id, u.site,
       timestamptz 'epoch' + u.ts_ms * interval '1 millisecond',
       u.seq, u.temperature_c, u.vibration_mm_s
FROM unnest(%s::text[], %s::text[], %s::bigint[], %s::bigint[], %s::float8[], %s::float8[])
     AS u(sensor_id, site, ts_ms, seq, temperature_c, vibration_mm_s)
ON CONFLICT (sensor_id, ts) DO NOTHING
"""


def _ssl_context() -> ssl.SSLContext:
    if not CA_BUNDLE.exists():
        raise RuntimeError(f"RDS CA bundle missing at {CA_BUNDLE}; refusing to connect without TLS verification")
    return ssl.create_default_context(cafile=str(CA_BUNDLE))


def connect(role: str = "app") -> pg8000.dbapi.Connection:
    host = os.environ["DB_HOST"]
    port = int(os.environ.get("DB_PORT", "5432"))
    if role == "admin":
        user = os.environ["DB_ADMIN_USER"]
        password = os.environ["DB_ADMIN_PASSWORD"]
    else:
        import boto3  # local import keeps unit tests free of AWS config

        user = os.environ["DB_APP_USER"]
        password = boto3.client("rds").generate_db_auth_token(
            DBHostname=host, Port=port, DBUsername=user, Region=os.environ["AWS_REGION"]
        )
    return pg8000.dbapi.connect(
        host=host,
        port=port,
        database=os.environ["DB_NAME"],
        user=user,
        password=password,
        ssl_context=_ssl_context(),
        timeout=15,
    )


def get_conn() -> pg8000.dbapi.Connection:
    """Reuse one connection per Lambda execution environment."""
    global _conn
    if _conn is None:
        _conn = connect("app")
    return _conn


def reset_conn() -> None:
    global _conn
    if _conn is not None:
        try:
            _conn.close()
        except Exception:  # noqa: BLE001, S110 - best effort
            pass
    _conn = None


def with_retry(fn):
    """Run fn(conn) once; on a connection-level failure reconnect and retry once."""
    try:
        return fn(get_conn())
    except (pg8000.dbapi.InterfaceError, OSError):
        reset_conn()
        return fn(get_conn())


def insert_readings(readings: Sequence[Reading]) -> int:
    """Idempotent bulk insert. Returns rows actually inserted (duplicates skipped)."""
    if not readings:
        return 0
    params = (
        [r.sensor_id for r in readings],
        [r.site for r in readings],
        [r.ts_ms for r in readings],
        [r.seq for r in readings],
        [r.temperature_c for r in readings],
        [r.vibration_mm_s for r in readings],
    )

    def _do(conn):
        cur = conn.cursor()
        try:
            cur.execute(INSERT_SQL, params)
            inserted = cur.rowcount
            conn.commit()
            return inserted
        except Exception:
            conn.rollback()
            raise

    return with_retry(_do)


BUCKETS = {
    "1m": "1 minute",
    "5m": "5 minutes",
    "15m": "15 minutes",
    "1h": "1 hour",
    "1d": "1 day",
}


def query_history(sensor_id: str, start: dt.datetime, end: dt.datetime, bucket: str, limit: int) -> list[dict]:
    if bucket == "raw":
        sql = """
            SELECT ts, temperature_c, vibration_mm_s, seq
            FROM readings
            WHERE sensor_id = %s AND ts >= %s AND ts < %s
            ORDER BY ts LIMIT %s
        """
        args = (sensor_id, start, end, limit)
        cols = ("ts", "temperature_c", "vibration_mm_s", "seq")
    else:
        interval = BUCKETS[bucket]  # whitelisted — never interpolate user input
        sql = """
            SELECT date_bin(%s::interval, ts, timestamptz 'epoch') AS bucket,
                   avg(temperature_c), max(temperature_c),
                   avg(vibration_mm_s), max(vibration_mm_s), count(*)
            FROM readings
            WHERE sensor_id = %s AND ts >= %s AND ts < %s
            GROUP BY 1 ORDER BY 1 LIMIT %s
        """
        args = (interval, sensor_id, start, end, limit)
        cols = ("bucket", "temperature_avg", "temperature_max", "vibration_avg", "vibration_max", "samples")

    def _do(conn):
        cur = conn.cursor()
        try:
            cur.execute(sql, args)
            rows = cur.fetchall()
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        out = []
        for row in rows:
            item = dict(zip(cols, row, strict=True))
            for k, v in item.items():
                if isinstance(v, dt.datetime):
                    item[k] = v.astimezone(dt.UTC).isoformat()
                elif isinstance(v, float):
                    item[k] = round(v, 4)
            out.append(item)
        return out

    return with_retry(_do)
