import base64
import gzip
import json

import pytest

from plantpulse.models import (
    InvalidReading,
    Reading,
    classify,
    collapse_latest,
    decode_kinesis_record,
    parse_archive_blob,
)

GOOD = {
    "schema": 1,
    "sensor_id": "motor-0001",
    "site": "plant-01",
    "ts": 1_763_400_000_000,
    "seq": 7,
    "temperature_c": 48.2,
    "vibration_mm_s": 1.1,
}


def kinesis(payload) -> dict:
    data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    return {"kinesis": {"data": base64.b64encode(data).decode(), "sequenceNumber": "1"}}


def test_round_trip():
    r = Reading.from_dict(GOOD)
    assert r.ts_ms == GOOD["ts"]
    assert r.to_dict()["ts"] == GOOD["ts"]


@pytest.mark.parametrize(
    "patch",
    [
        {"sensor_id": "bad id with spaces"},
        {"sensor_id": "x" * 65},
        {"site": None},
        {"ts": 1},
        {"ts": "1763400000000"},
        {"seq": -1},
        {"temperature_c": "hot"},
        {"temperature_c": float("nan")},
        {"temperature_c": 1000},
        {"vibration_mm_s": -0.1},
        {"vibration_mm_s": True},
    ],
)
def test_rejects_invalid(patch):
    with pytest.raises(InvalidReading):
        Reading.from_dict({**GOOD, **patch})


def test_rejects_non_object():
    with pytest.raises(InvalidReading):
        Reading.from_dict([1, 2, 3])


@pytest.mark.parametrize(
    "vib,temp,level",
    [(1.0, 50, "ok"), (2.8, 50, "warning"), (4.5, 50, "critical"), (1.0, 81, "warning"), (1.0, 96, "critical")],
)
def test_classify(vib, temp, level):
    assert classify(Reading.from_dict({**GOOD, "vibration_mm_s": vib, "temperature_c": temp})) == level


def test_decode_kinesis_record():
    assert decode_kinesis_record(kinesis(GOOD)) == GOOD
    with pytest.raises(InvalidReading):
        decode_kinesis_record(kinesis(b"{not json"))


def test_collapse_latest_keeps_newest_per_sensor():
    a1 = Reading.from_dict({**GOOD, "ts": GOOD["ts"], "seq": 1})
    a2 = Reading.from_dict({**GOOD, "ts": GOOD["ts"] + 5000, "seq": 2})
    b1 = Reading.from_dict({**GOOD, "sensor_id": "motor-0002", "seq": 1})
    latest = collapse_latest([a2, b1, a1])  # order must not matter
    assert latest["motor-0001"] is a2
    assert latest["motor-0002"] is b1


def test_parse_archive_blob_gzip_and_plain():
    lines = [json.dumps(GOOD), "garbage", json.dumps({**GOOD, "seq": 8}), ""]
    raw = "\n".join(lines).encode()
    for blob in (raw, gzip.compress(raw)):
        readings, rejected = parse_archive_blob(blob)
        assert [r.seq for r in readings] == [7, 8]
        assert rejected == 1
