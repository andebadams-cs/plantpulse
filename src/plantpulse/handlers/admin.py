"""Admin operations that need the master DB user. Invoked only from CI/CLI.

{"action": "migrate"}                         create schema + IAM-auth app role
{"action": "stats"}                           row counts for verification
{"action": "truncate", "confirm": "<db name>"} wipe history (outage drill only)
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from plantpulse import db
from plantpulse.observability import get_logger

log = get_logger(__name__)

SQL_DIR = Path(__file__).resolve().parent.parent / "sql"
IDENT = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")


def _ident(name: str) -> str:
    if not IDENT.match(name):
        raise ValueError(f"unsafe identifier {name!r}")
    return name


def render_migration() -> list[str]:
    text = (SQL_DIR / "001_schema.sql").read_text()
    text = text.replace("{{APP_USER}}", _ident(os.environ["DB_APP_USER"]))
    text = text.replace("{{DB_NAME}}", _ident(os.environ["DB_NAME"]))
    # Statements are separated by a line containing only '--;' (DO blocks contain ';').
    return [s.strip() for s in text.split("\n--;\n") if s.strip()]


def _run(statements: list[str], fetch: bool = False):
    conn = db.connect("admin")
    try:
        cur = conn.cursor()
        result = None
        for stmt in statements:
            cur.execute(stmt)
        if fetch:
            result = cur.fetchone()
        conn.commit()
        return result
    finally:
        conn.close()


def handler(event, context):
    action = event.get("action")
    if action == "migrate":
        stmts = render_migration()
        _run(stmts)
        log.info("migration applied (%d statements)", len(stmts))
        return {"ok": True, "statements": len(stmts)}

    if action == "stats":
        row = _run(
            [
                """SELECT count(*), count(DISTINCT sensor_id),
                          min(ts)::text, max(ts)::text,
                          pg_size_pretty(pg_total_relation_size('readings'))
                   FROM readings"""
            ],
            fetch=True,
        )
        return {"rows": row[0], "sensors": row[1], "min_ts": row[2], "max_ts": row[3], "size": row[4]}

    if action == "truncate":
        if os.environ.get("ALLOW_TRUNCATE") != "true":
            raise PermissionError("truncate disabled in this environment")
        if event.get("confirm") != os.environ["DB_NAME"]:
            raise PermissionError("confirm must equal the database name")
        _run(["TRUNCATE readings"])
        log.warning("readings truncated (outage drill)")
        return {"ok": True, "truncated": True}

    raise ValueError(f"unknown action {action!r}")
