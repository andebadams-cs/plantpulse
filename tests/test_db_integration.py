"""Integration tests against a real Postgres. Skipped unless PLANTPULSE_TEST_PG is set.

docker run -d -p 5432:5432 -e POSTGRES_PASSWORD=pw -e POSTGRES_DB=plantpulse postgres:16
psql ... -c "CREATE ROLE rds_iam"          # stand-in for the RDS built-in role
PLANTPULSE_TEST_PG=host=localhost,port=5432,user=postgres,password=pw pytest tests/test_db_integration.py
"""

import datetime as dt
import os

import pg8000.dbapi
import pytest

from plantpulse import db
from plantpulse.handlers import admin
from plantpulse.models import Reading

DSN = os.environ.get("PLANTPULSE_TEST_PG")
pytestmark = pytest.mark.skipif(not DSN, reason="PLANTPULSE_TEST_PG not set")

T0 = 1_763_400_000_000


def _connect(*_args, **_kwargs):
    kw = dict(p.split("=", 1) for p in DSN.split(","))
    kw["port"] = int(kw.get("port", 5432))
    return pg8000.dbapi.connect(database="plantpulse", **kw)


@pytest.fixture(autouse=True)
def fresh_db(monkeypatch):
    monkeypatch.setenv("DB_APP_USER", "plantpulse_app")
    monkeypatch.setenv("DB_NAME", "plantpulse")
    monkeypatch.setattr(db, "connect", _connect)
    db.reset_conn()
    admin.handler({"action": "migrate"}, None)
    admin.handler({"action": "migrate"}, None)  # idempotent
    c = _connect()
    c.cursor().execute("TRUNCATE readings")
    c.commit()
    c.close()
    yield
    db.reset_conn()


def make(sensor="motor-0001", i=0, vib=1.0):
    return Reading(sensor, "plant-01", T0 + i * 1000, i, 50.0 + i, vib)


def test_insert_is_idempotent():
    batch = [make(i=i) for i in range(100)]
    assert db.insert_readings(batch) == 100
    assert db.insert_readings(batch) == 0  # replay/retry = no-op
    assert db.insert_readings(batch[:10] + [make(i=100)]) == 1
    assert admin.handler({"action": "stats"}, None)["rows"] == 101


def test_millisecond_precision_preserved():
    db.insert_readings([make(i=0), Reading("motor-0001", "plant-01", T0 + 1, 1, 1.0, 1.0)])
    rows = db.query_history(
        "motor-0001",
        dt.datetime.fromtimestamp(T0 / 1000, dt.UTC),
        dt.datetime.fromtimestamp(T0 / 1000 + 1, dt.UTC),
        "raw",
        10,
    )
    assert len(rows) == 2


def test_bucketed_history():
    db.insert_readings([make(i=i, vib=float(i % 5)) for i in range(180)])  # 3 minutes at 1 Hz
    start = dt.datetime.fromtimestamp(T0 / 1000, dt.UTC)
    pts = db.query_history("motor-0001", start, start + dt.timedelta(hours=1), "1m", 100)
    assert sum(p["samples"] for p in pts) == 180
    assert all(p["vibration_max"] == 4.0 for p in pts)


def test_app_role_is_least_privilege():
    c = _connect()
    cur = c.cursor()
    cur.execute(
        "SELECT privilege_type FROM information_schema.role_table_grants "
        "WHERE grantee = 'plantpulse_app' AND table_name = 'readings' ORDER BY 1"
    )
    assert [r[0] for r in cur.fetchall()] == ["INSERT", "SELECT"]
    c.close()
