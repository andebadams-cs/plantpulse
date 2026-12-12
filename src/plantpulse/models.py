"""Domain model for a single sensor reading: parsing, validation, classification.

Everything in this module is pure (no AWS calls) so it is fully unit-testable.
"""

from __future__ import annotations

import base64
import gzip
import json
import math
import re
from collections.abc import Iterable, Iterator
from dataclasses import asdict, dataclass

ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
MIN_TS_MS = 1_500_000_000_000  # 2017-07-14 — anything older is a bad clock
MAX_TS_MS = 4_102_444_800_000  # 2100-01-01

# ISO 10816-3 (group 2, rigid foundation) velocity RMS zones, mm/s.
VIBRATION_WARNING_MM_S = 2.8
VIBRATION_CRITICAL_MM_S = 4.5
TEMPERATURE_WARNING_C = 80.0
TEMPERATURE_CRITICAL_C = 95.0


class InvalidReading(ValueError):
    """Raised when a payload fails schema validation."""


def _require_id(d: dict, key: str) -> str:
    v = d.get(key)
    if not isinstance(v, str) or not ID_PATTERN.match(v):
        raise InvalidReading(f"{key} must match {ID_PATTERN.pattern}")
    return v


def _require_float(d: dict, key: str, lo: float, hi: float) -> float:
    v = d.get(key)
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise InvalidReading(f"{key} must be a number")
    v = float(v)
    if not math.isfinite(v) or not lo <= v <= hi:
        raise InvalidReading(f"{key}={v} outside [{lo}, {hi}]")
    return v


def _require_int(d: dict, key: str, lo: int, hi: int) -> int:
    v = d.get(key)
    if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
        raise InvalidReading(f"{key} must be an integer in [{lo}, {hi}]")
    return v


@dataclass(frozen=True, slots=True)
class Reading:
    sensor_id: str
    site: str
    ts_ms: int
    seq: int
    temperature_c: float
    vibration_mm_s: float

    @classmethod
    def from_dict(cls, d: object) -> Reading:
        if not isinstance(d, dict):
            raise InvalidReading("payload must be a JSON object")
        return cls(
            sensor_id=_require_id(d, "sensor_id"),
            site=_require_id(d, "site"),
            ts_ms=_require_int(d, "ts", MIN_TS_MS, MAX_TS_MS),
            seq=_require_int(d, "seq", 0, 2**62),
            temperature_c=_require_float(d, "temperature_c", -60.0, 400.0),
            vibration_mm_s=_require_float(d, "vibration_mm_s", 0.0, 200.0),
        )

    def to_dict(self) -> dict:
        d = asdict(self)
        d["ts"] = d.pop("ts_ms")
        return d

    @property
    def sort_key(self) -> tuple[int, int]:
        return (self.ts_ms, self.seq)


def classify(r: Reading) -> str:
    """Map a reading to an alert level used by dashboards and the API."""
    if r.vibration_mm_s >= VIBRATION_CRITICAL_MM_S or r.temperature_c >= TEMPERATURE_CRITICAL_C:
        return "critical"
    if r.vibration_mm_s >= VIBRATION_WARNING_MM_S or r.temperature_c >= TEMPERATURE_WARNING_C:
        return "warning"
    return "ok"


def decode_kinesis_record(record: dict) -> object:
    """Decode the base64 JSON payload of a Lambda Kinesis event record."""
    raw = base64.b64decode(record["kinesis"]["data"])
    try:
        return json.loads(raw)
    except json.JSONDecodeError as e:
        raise InvalidReading(f"not JSON: {e}") from e


def collapse_latest(readings: Iterable[Reading]) -> dict[str, Reading]:
    """Keep only the newest reading per sensor (cuts DynamoDB writes per batch)."""
    latest: dict[str, Reading] = {}
    for r in readings:
        cur = latest.get(r.sensor_id)
        if cur is None or r.sort_key > cur.sort_key:
            latest[r.sensor_id] = r
    return latest


def iter_archive_lines(blob: bytes) -> Iterator[str]:
    """Yield JSON lines from a Firehose archive object (gzip or plain)."""
    if blob[:2] == b"\x1f\x8b":
        blob = gzip.decompress(blob)
    for line in blob.decode("utf-8").splitlines():
        line = line.strip()
        if line:
            yield line


def parse_archive_blob(blob: bytes) -> tuple[list[Reading], int]:
    """Parse an archive object into readings; returns (readings, rejected_count)."""
    good: list[Reading] = []
    rejected = 0
    for line in iter_archive_lines(blob):
        try:
            good.append(Reading.from_dict(json.loads(line)))
        except (json.JSONDecodeError, InvalidReading):
            rejected += 1
    return good, rejected
