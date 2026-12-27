"""Parse and validate revision events from CSV, Parquet or JSON. Pure: no database access.

Rows that fail are quarantined with a reason; nothing partial is written for a rejected file.
"""

import csv
import hashlib
import io
import json
import re
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from itertools import islice
from typing import TYPE_CHECKING

from chronos_x.fixtures.generate import CSV_COLUMNS

if TYPE_CHECKING:
    from pyarrow.parquet import ParquetFile

SERIES_KEY = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
EVENT_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
UNITS = {"portions", "units", "kwh", "kg"}
MAX_UNPACKED = 256 * 1024 * 1024
# What a mapped file gets for a field it does not have. The uploader sees these texts and agrees.
DEFAULTS = {
    "event_id": "made from series, day and revision",
    "event_at": "start of the day, UTC",
    "available_at": "06:00 UTC on the next day (an assumption)",
    "revision": "1",
    "unit": "units",
    "censored": "false",
    "source": "upload",
}
ColumnMap = Mapping[str, str | None]  # contract column -> file column, None = use the default


class FileRejected(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Event:
    event_id: str
    series_key: str
    period: date
    event_at: datetime
    available_at: datetime
    revision: int
    value: float | None  # None = tombstone (target 'DELETE')
    unit: str
    censored: bool
    source: str
    digest: str


@dataclass
class Issue:
    severity: str
    code: str
    message: str
    series_key: str | None = None
    period: date | None = None
    row_number: int | None = None
    raw: dict[str, str] | None = None


@dataclass
class Parsed:
    events: list[Event] = field(default_factory=list)
    issues: list[Issue] = field(default_factory=list)
    rows_total: int = 0


def _utc(text: str) -> datetime:
    ts = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if ts.tzinfo is None:
        raise ValueError("timestamp has no UTC offset (ambiguous local time)")
    return ts


def _row_digest(row: dict[str, str]) -> str:
    return hashlib.sha256(json.dumps(row, sort_keys=True).encode()).hexdigest()


def _event(row: dict[str, str]) -> Event:
    key, eid = row["series_id"].strip(), row["event_id"].strip()
    if not SERIES_KEY.match(key):
        raise ValueError("series_id must be 1-64 chars of letters, digits, '.', '_' or '-'")
    if not EVENT_ID.match(eid):
        raise ValueError("event_id must be 1-128 safe characters")
    period = date.fromisoformat(row["period"])
    event_at, available_at = _utc(row["event_at"]), _utc(row["available_at"])
    if available_at < event_at:
        raise ValueError("available_at is earlier than event_at")
    revision = int(row["revision"])
    if revision < 1:
        raise ValueError("revision must be >= 1")
    value: float | None = None
    if row["target"].strip().upper() != "DELETE":
        value = float(row["target"])
    if value is not None and (not value >= 0 or value == float("inf")):
        raise ValueError("target must be a finite non-negative number")
    unit = row["unit"].strip().lower()
    if unit not in UNITS:
        raise ValueError(f"unit must be one of {sorted(UNITS)}")
    if row["censored"].strip().lower() not in ("true", "false"):
        raise ValueError("censored must be true or false")
    return Event(
        eid, key, period, event_at, available_at, revision, value, unit,
        row["censored"].strip().lower() == "true", row["source"].strip()[:64] or "upload",
        _row_digest({k: row[k] for k in CSV_COLUMNS}),
    )  # fmt: skip


def read_csv(raw: bytes) -> tuple[list[str], Iterator[dict[str, str]]]:
    """Column names and lazily read rows. Every unreadable file ends as FileRejected."""
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as e:
        raise FileRejected("encoding", "file is not valid UTF-8") from e
    if "\x00" in text:
        raise FileRejected("binary", "file contains binary content")
    reader = csv.DictReader(io.StringIO(text))

    def rows() -> Iterator[dict[str, str]]:
        try:
            yield from reader
        except csv.Error as e:
            raise FileRejected("format", f"file is not readable CSV: {e}") from e

    try:
        return list(reader.fieldnames or ()), rows()
    except csv.Error as e:
        raise FileRejected("format", f"file is not readable CSV: {e}") from e


def _parquet(raw: bytes, max_unpacked: int) -> "ParquetFile":
    """Shape and decompressed size are checked from the footer, before any data is read."""
    import pyarrow as pa
    import pyarrow.parquet as pq

    f = pq.ParquetFile(io.BytesIO(raw))
    if any(pa.types.is_nested(t) for t in f.schema_arrow.types):
        raise FileRejected("schema", "nested columns are not accepted")
    if sum(f.metadata.row_group(i).total_byte_size for i in range(f.num_row_groups)) > max_unpacked:
        raise FileRejected("too_large", "decompressed data exceeds the parser limit")
    return f


def parse_csv(raw: bytes, max_rows: int, mapping: ColumnMap | None = None) -> Parsed:
    columns, rows = read_csv(raw)
    _check_header(columns, mapping)
    return _parse_rows(enumerate((_rename(r, mapping) for r in rows), start=2), max_rows)


def parse_parquet(
    raw: bytes, max_rows: int, mapping: ColumnMap | None = None,
    max_uncompressed: int = MAX_UNPACKED,
) -> Parsed:  # fmt: skip
    """Same contract as the CSV. Size, column and row limits are read from the footer first."""
    import pyarrow as pa

    try:
        f = _parquet(raw, max_uncompressed)
        _check_header(f.schema_arrow.names, mapping)
        if f.metadata.num_rows > max_rows:
            raise FileRejected("too_many_rows", f"more than {max_rows} rows")
        rows = f.read(
            columns=sorted({c for c in mapping.values() if c}) if mapping else None
        ).to_pylist()
    except (pa.ArrowException, OSError) as e:
        raise FileRejected("format", "file is not readable Parquet") from e
    texts = (_rename(_text(r), mapping) for r in rows)
    return _parse_rows(enumerate(texts, start=1), max_rows)


def preview(raw: bytes, kind: str, rows: int = 5) -> dict[str, object]:
    """The file's columns, a few rows, and a guess at which column is which. Stores nothing."""
    import pyarrow as pa

    sample: list[dict[str, str]]
    if kind == "csv":
        columns, records = read_csv(raw)
        sample = [{c: r.get(c) or "" for c in columns} for r in islice(records, rows)]
    else:
        try:
            f = _parquet(raw, MAX_UNPACKED)
            columns = f.schema_arrow.names
            batch = next(f.iter_batches(batch_size=rows), None) if len(columns) <= 200 else None
            sample = [_text(r) for r in batch.to_pylist()] if batch else []
        except (pa.ArrowException, OSError) as e:
            raise FileRejected("format", "file is not readable Parquet") from e
    if not columns or len(columns) > 200 or len(set(columns)) != len(columns):
        raise FileRejected("schema", "expected 1 to 200 columns with different names")

    def plain(name: str) -> str:
        return re.sub(r"[^a-z0-9]", "", name.lower())

    known = {plain(c): c for c in reversed(columns)}
    return {
        "columns": columns,
        "rows": [{c: v[:80] for c, v in r.items()} for r in sample],
        "suggested": {c: c if c in columns else known.get(plain(c)) for c in CSV_COLUMNS},
        "defaults": DEFAULTS,
    }


def parse_events(raw: bytes, max_rows: int, mapping: ColumnMap | None = None) -> Parsed:
    """A JSON array of event objects, as posted to /events/batch or read from the stream."""
    try:
        rows = json.loads(raw)
    except (ValueError, RecursionError) as e:
        raise FileRejected("format", "body is not valid JSON") from e
    if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
        raise FileRejected("schema", "expected an array of event objects")
    texts = [_text({"source": "api", "censored": False} | r) for r in rows]
    for t in texts:
        _check_header(tuple(t))
    return _parse_rows(enumerate(texts, start=1), max_rows)


PARSERS = {"csv": parse_csv, "parquet": parse_parquet, "events": parse_events}


def _text(row: Mapping[str, object]) -> dict[str, str]:
    """Typed values in the spelling the CSV contract uses, so digests agree across formats."""

    def one(v: object) -> str:
        if isinstance(v, bool):
            return str(v).lower()
        if isinstance(v, datetime):
            return v.isoformat().replace("+00:00", "Z")
        return repr(v).removesuffix(".0") if isinstance(v, float) else str(v)

    return {k: one(v) for k, v in row.items()}


def _rename(row: dict[str, str], mapping: ColumnMap | None) -> dict[str, str]:
    if mapping is None or None in row:  # surplus cells: _parse_rows reports the row
        return row
    out = {c: row[src] for c, src in mapping.items() if src}
    if None in out.values() or len(out) == len(mapping):
        return out
    out = {"revision": "1", "unit": "units", "censored": "false", "source": "upload"} | out
    day = out["period"].strip()
    out.setdefault("event_id", f"{out['series_id'].strip()}:{day}:{out['revision'].strip()}")
    out.setdefault("event_at", f"{day}T00:00:00Z")
    if "available_at" not in out:
        try:
            out["available_at"] = f"{date.fromisoformat(day) + timedelta(days=1)}T06:00:00Z"
        except (ValueError, OverflowError):
            out["available_at"] = ""  # _event reports the bad day
    return out


def _check_header(columns: Iterable[str], mapping: ColumnMap | None = None) -> None:
    header = tuple(columns)
    if len(set(header)) != len(header):
        raise FileRejected("schema", "two columns have the same name")
    if mapping is not None:  # unmapped columns were shown to the user and are left out
        header = tuple(
            c for c, src in mapping.items() if src in header or (src is None and c in DEFAULTS)
        )
    missing = [c for c in CSV_COLUMNS if c not in header]
    extra = [c for c in header if c not in CSV_COLUMNS]
    if missing or extra:
        raise FileRejected("schema", f"schema mismatch: missing={missing} unexpected={extra}")


def _parse_rows(numbered: Iterable[tuple[int, dict[str, str]]], max_rows: int) -> Parsed:
    out = Parsed()
    seen: dict[tuple[str, str], Event] = {}
    slots: dict[tuple[str, date, int], Event] = {}
    units: dict[str, str] = {}
    for n, row in numbered:
        out.rows_total += 1
        if out.rows_total > max_rows:
            raise FileRejected("too_many_rows", f"more than {max_rows} rows")
        if None in row or any(v is None for v in row.values()):
            out.issues.append(Issue("error", "malformed_row", "wrong column count", row_number=n))
            continue
        try:
            ev = _event(row)
        except (ValueError, KeyError) as e:
            out.issues.append(
                Issue("error", "invalid_row", str(e), row.get("series_id"), None, n, row)
            )
            continue
        if units.setdefault(ev.series_key, ev.unit) != ev.unit:
            out.issues.append(
                Issue("error", "unit_change", f"unit {ev.unit} differs from "
                      f"{units[ev.series_key]}", ev.series_key, ev.period, n, row)
            )  # fmt: skip
            continue
        prior = seen.get((ev.source, ev.event_id))
        if prior is not None:
            code, sev = (
                ("duplicate", "info") if prior.digest == ev.digest else ("conflict", "error")
            )
            out.issues.append(Issue(sev, code, f"event_id {ev.event_id} repeated", ev.series_key,
                                    ev.period, n, row if sev == "error" else None))  # fmt: skip
            continue
        slot = (ev.series_key, ev.period, ev.revision)
        if slot in slots:
            out.issues.append(Issue("error", "revision_conflict", "two events claim the same "
                                    "series/period/revision", ev.series_key, ev.period, n, row))  # fmt: skip
            continue
        seen[(ev.source, ev.event_id)] = slots[slot] = ev
        out.events.append(ev)
    out.issues.extend(profile_issues(out.events))
    return out


def profile_issues(events: list[Event]) -> list[Issue]:
    """Warnings on accepted data. Spikes are flagged for review, never removed."""
    issues: list[Issue] = []
    by_series: dict[str, list[Event]] = {}
    for e in events:
        by_series.setdefault(e.series_key, []).append(e)
    for key, evs in sorted(by_series.items()):
        periods = sorted({e.period for e in evs})
        span = (periods[-1] - periods[0]).days + 1
        if (gaps := span - len(periods)) > 0:
            have = set(periods)
            missing = [
                p for i in range(span)
                if (p := date.fromordinal(periods[0].toordinal() + i)) not in have
            ]  # fmt: skip
            issues.append(Issue("warning", "missing_periods",
                                f"{gaps} missing day(s): {', '.join(map(str, missing[:6]))}"
                                f"{' …' if gaps > 6 else ''}", key))  # fmt: skip
        if c := sum(e.censored for e in evs if e.revision == 1):
            issues.append(Issue("warning", "censored", f"{c} day(s) sold out: observed sales "
                                "are a lower bound on demand", key))  # fmt: skip
        if r := sum(e.revision > 1 for e in evs):
            issues.append(Issue("info", "revisions", f"{r} later correction(s) retained", key))
        late = [e for e in evs if e.revision == 1 and (e.available_at.date() - e.period).days > 1]
        if late:
            issues.append(Issue("warning", "late_report", f"{len(late)} first report(s) arrived "
                                "more than one day late", key))  # fmt: skip
        vals = sorted(e.value for e in evs if e.value is not None)
        if not vals:
            continue
        med = vals[len(vals) // 2]
        mad = sorted(abs(v - med) for v in vals)[len(vals) // 2] or 1.0
        spikes = [e for e in evs if e.value is not None and abs(e.value - med) / (1.4826 * mad) > 4]
        if spikes:
            issues.append(Issue("warning", "outlier", f"{len(spikes)} value(s) beyond 4 robust "
                                "SDs kept for review", key))  # fmt: skip
    return issues
