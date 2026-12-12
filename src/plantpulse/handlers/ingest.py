"""Kinesis -> Lambda consumer: validate, write history (Postgres) and latest (DynamoDB).

Failure model
-------------
* Malformed records are counted and dropped here. They are NOT lost: Firehose
  archives the raw stream to S3 independently of this function.
* Any infrastructure error raises, so Lambda retries the batch (with
  bisect-on-error). Both writes are idempotent, so retries never duplicate data.
* After max retries the batch metadata goes to the SQS on-failure destination.
"""

from __future__ import annotations

import time

from plantpulse import db, latest_store
from plantpulse.models import InvalidReading, Reading, collapse_latest, decode_kinesis_record
from plantpulse.observability import emit_metrics, get_logger

log = get_logger(__name__)


def parse_batch(records: list[dict]) -> tuple[list[Reading], int]:
    good: list[Reading] = []
    rejected = 0
    for rec in records:
        try:
            good.append(Reading.from_dict(decode_kinesis_record(rec)))
        except (InvalidReading, ValueError, KeyError) as e:
            rejected += 1
            log.warning("rejected record seq=%s: %s", rec.get("kinesis", {}).get("sequenceNumber"), e)
    return good, rejected


def handler(event, context):
    records = event.get("Records", [])
    readings, rejected = parse_batch(records)

    inserted = 0
    written = stale = 0
    if readings:
        inserted = db.insert_readings(readings)
        written, stale = latest_store.upsert_latest(collapse_latest(readings).values())

    now_ms = time.time() * 1000
    oldest = min((r.ts_ms for r in readings), default=now_ms)
    emit_metrics(
        "ingest",
        {
            "RecordsReceived": len(records),
            "RecordsRejected": rejected,
            "RowsInserted": inserted,
            "DuplicatesSkipped": len(readings) - inserted,
            "LatestWrites": written,
        },
    )
    emit_metrics("ingest", {"EndToEndLagMs": max(0.0, now_ms - oldest)}, unit="Milliseconds")
    return {"received": len(records), "rejected": rejected, "inserted": inserted, "latest_written": written}
