import io
import json
from datetime import UTC, date, datetime, timedelta

import numpy as np
import pyarrow as pa
import pyarrow.csv as pacsv
import pyarrow.parquet as pq
import pytest

from chronos_x.analytics.diagnostics import diagnose
from chronos_x.chronos.interfaces import History
from chronos_x.fixtures.generate import CSV_COLUMNS
from chronos_x.ingestion.covariates import parse_covariates
from chronos_x.ingestion.replay import replay
from chronos_x.ingestion.validate import (
    FileRejected,
    parse_csv,
    parse_events,
    parse_parquet,
    preview,
)

EVENT = {"event_id": "e17", "series_id": "hotel-07", "period": "2026-01-05",
         "event_at": "2026-01-05T05:30:00Z", "available_at": "2026-01-05T06:00:00Z", "revision": 1,
         "target": 100, "unit": "portions", "censored": False, "source": "demo"}  # fmt: skip


def as_csv(rows: list[dict]) -> bytes:
    lines = [",".join(CSV_COLUMNS)]
    lines += [",".join(str(r[c]).replace("False", "false") for c in CSV_COLUMNS) for r in rows]
    return "\n".join(lines).encode()


def as_parquet(table: pa.Table) -> bytes:
    buf = io.BytesIO()
    pq.write_table(table, buf)
    return buf.getvalue()


def test_the_same_event_has_one_digest_in_every_format() -> None:
    raw = as_csv([EVENT])
    typed = as_parquet(pa.Table.from_pylist([EVENT | {"target": 100.0}]))
    events = [parse_csv(raw, 10).events, parse_parquet(typed, 10).events,
              parse_events(json.dumps([EVENT]).encode(), 10).events]  # fmt: skip
    assert all(len(e) == 1 for e in events)
    assert len({e[0].digest for e in events}) == 1


def test_parquet_limits_and_malformed_content_are_rejected() -> None:
    good = as_parquet(pacsv.read_csv(io.BytesIO(as_csv([EVENT, EVENT | {"event_id": "e18"}]))))
    with pytest.raises(FileRejected, match="more than 1 rows"):
        parse_parquet(good, 1)
    with pytest.raises(FileRejected, match="parser limit"):
        parse_parquet(good, 10, max_uncompressed=10)
    with pytest.raises(FileRejected, match="not readable"):
        parse_parquet(b"PK\x03\x04 not parquet", 10)
    with pytest.raises(FileRejected, match="schema mismatch"):
        parse_parquet(as_parquet(pa.table({"a": [1]})), 10)
    for body in (b"[[[", b'{"a": 1}', b"[" * 100_000):
        with pytest.raises(FileRejected):
            parse_events(body, 10)


def test_a_mapping_gives_the_same_events_as_the_plain_file() -> None:
    plain = as_csv([EVENT]).decode()
    renamed = plain.replace("series_id", "Hotel", 1).replace("event_id", "Event ID", 1)
    head, row = renamed.split("\n")
    raw = f"{head},note\n{row},hello".encode()
    guess = preview(raw, "csv")
    assert guess["suggested"] == {c: c for c in CSV_COLUMNS} | {
        "event_id": "Event ID", "series_id": None}  # fmt: skip
    assert guess["rows"][0]["note"] == "hello"  # type: ignore[index]
    mapping = {c: c for c in CSV_COLUMNS} | {"event_id": "Event ID", "series_id": "Hotel"}
    typed = as_parquet(pacsv.read_csv(io.BytesIO(raw)))
    want = parse_csv(plain.encode(), 10).events
    assert parse_csv(raw, 10, mapping).events == want == parse_parquet(typed, 10, mapping).events
    assert preview(typed, "parquet")["columns"] == guess["columns"]
    with pytest.raises(FileRejected, match="missing=.'series_id'"):
        parse_csv(raw, 10, mapping | {"series_id": "Nope"})
    for hostile in (b"target,target\n1,2", b"", b'a,b\n"' + b"x" * 200_000 + b'",1'):
        with pytest.raises(FileRejected):
            preview(hostile, "csv")
        with pytest.raises(FileRejected):
            parse_csv(hostile, 10)
        with pytest.raises(FileRejected):
            parse_covariates(hostile, 10)
    long_cell = ",".join(CSV_COLUMNS).encode() + b'\n"' + b"x" * 200_000 + b'"'
    with pytest.raises(FileRejected, match="not readable CSV"):
        parse_csv(long_cell, 10)


def test_a_plain_sales_file_gets_the_documented_defaults() -> None:
    raw = b"day,hotel,sold\n2025-04-01,h1,50\nsoon,h1,5\n9999-12-31,h1,5\n2025-04-02,h1\n"
    mapping: dict[str, str | None] = dict.fromkeys(CSV_COLUMNS)
    mapping |= {"period": "day", "series_id": "hotel", "target": "sold"}
    out = parse_csv(raw, 10, mapping)
    (e,) = out.events
    assert (e.event_id, e.revision, e.value, e.unit) == ("h1:2025-04-01:1", 1, 50.0, "units")
    assert e.available_at == datetime(2025, 4, 2, 6, tzinfo=UTC)
    assert [i.code for i in out.issues[:3]] == ["invalid_row", "invalid_row", "malformed_row"]
    with pytest.raises(FileRejected, match="missing=.'target'"):
        parse_csv(raw, 10, mapping | {"target": None})


def test_ambiguous_local_time_is_quarantined_and_dst_offsets_resolve_it() -> None:
    """01:30 on 2026-10-25 happens twice in London; only the UTC offset says which one is meant."""
    base = EVENT | {"period": "2026-10-25", "available_at": "2026-10-25T06:00:00Z"}
    naive = base | {"event_at": "2026-10-25T01:30:00"}
    bst = base | {"event_id": "a", "event_at": "2026-10-25T01:30:00+01:00"}
    gmt = base | {"event_id": "b", "revision": 2, "event_at": "2026-10-25T01:30:00+00:00"}
    out = parse_events(json.dumps([naive, bst, gmt]).encode(), 10)
    assert [i.code for i in out.issues if i.severity == "error"] == ["invalid_row"]
    first, second = out.events
    assert second.event_at - first.event_at == timedelta(hours=1)


def test_replay_matches_hand_result_with_live_receipt() -> None:
    correction = EVENT | {"event_id": "e18", "revision": 2, "target": 130}
    received = datetime(2026, 1, 9, 20, tzinfo=UTC)
    files = [
        ("csv", as_csv([EVENT]), None, None),
        ("events", json.dumps([correction]).encode(), received, None),
    ]
    before, rows, events = replay(files, received - timedelta(seconds=1), 100, seed=1)
    after, _, _ = replay(files, received, 100, seed=2)
    assert (rows, events) == (1, 2) and before != after
    only_first, _, _ = replay(files[:1], received, 100, seed=3)
    assert before == only_first  # the correction claims early availability but arrived later


def test_covariate_file_validation() -> None:
    text = ("series_id,name,target_date,value,issued_at\n"
            "h,temperature,2026-01-05,3.5,2026-01-01T05:00:00Z\n"
            "h,temperature,2026-01-05,4.0,2026-01-01T05:00:00Z\n"
            "h,temperature,2026-01-05,nan,2026-01-02T05:00:00Z\n"
            "h,Bad Name,2026-01-05,1,2026-01-02T05:00:00Z\n")  # fmt: skip
    out = parse_covariates(text.encode(), 10)
    assert len(out.rows) == 1 and len(out.issues) == 3 and out.rows_total == 4
    with pytest.raises(FileRejected):
        parse_covariates(b"a,b\n1,2\n", 10)


def test_diagnostics_recover_a_known_weekly_pattern() -> None:
    rng = np.random.default_rng(0)
    t = np.arange(210)
    y = 100 + 25 * np.sin(2 * np.pi * t / 7) + rng.normal(0, 2, 210)
    y[30] = np.nan
    clean = diagnose(History(date(2025, 1, 6), y, np.zeros(210, bool)), [])
    assert clean["stl"]["seasonal_strength"] > 0.9 and clean["outliers"] == []
    y[100] = 400.0
    d = diagnose(History(date(2025, 1, 6), y, np.zeros(210, bool)), [])
    assert int(np.argmax(d["acf"][:10])) + 1 == 7
    assert [o["value"] for o in d["outliers"]] == [400.0]
    assert d["calendar"]["status"][4][2] == 0  # day 30 = week 4, Wednesday, missing
    assert "unit root" in d["stationarity"]["adf"]["null"]


def test_diagnostics_on_constant_and_short_series_say_so() -> None:
    flat = diagnose(History(date(2025, 1, 6), np.full(90, 5.0), np.zeros(90, bool)), [])
    assert "skipped" in flat["stationarity"] and set(flat["acf"]) == {None}
    short = diagnose(History(date(2025, 1, 6), np.ones(10), np.zeros(10, bool)), [])
    assert "insufficient" in short
