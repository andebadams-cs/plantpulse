"""DynamoDB "latest value" store: one item per sensor, never goes backwards in time."""

import os
from collections.abc import Iterable
from decimal import Decimal

from plantpulse.models import Reading, classify

_table = None


def table():
    global _table
    if _table is None:
        import boto3

        _table = boto3.resource("dynamodb").Table(os.environ["LATEST_TABLE"])
    return _table


def to_item(r: Reading) -> dict:
    # DynamoDB doesn't accept Python floats, so numbers become Decimal.
    return {
        "sensor_id": r.sensor_id,
        "site": r.site,
        "ts_ms": r.ts_ms,
        "seq": r.seq,
        "temperature_c": Decimal(str(round(r.temperature_c, 4))),
        "vibration_mm_s": Decimal(str(round(r.vibration_mm_s, 4))),
        "level": classify(r),
    }


def upsert_latest(readings: Iterable[Reading]) -> tuple[int, int]:
    """Write each reading only if it's newer than what's stored. Returns (written, skipped)."""
    t = table()
    written = skipped = 0
    for r in readings:
        try:
            t.put_item(
                Item=to_item(r),
                ConditionExpression="attribute_not_exists(ts_ms) OR ts_ms < :ts",
                ExpressionAttributeValues={":ts": r.ts_ms},
            )
            written += 1
        except t.meta.client.exceptions.ConditionalCheckFailedException:
            skipped += 1  # an older reading arrived late; ignore it
    return written, skipped