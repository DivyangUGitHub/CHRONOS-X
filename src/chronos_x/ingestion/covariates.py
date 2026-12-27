"""Parse a known-future covariate CSV: one row per published value (vintage)."""

import math
import re
from dataclasses import dataclass, field
from datetime import date, datetime

from chronos_x.ingestion.validate import SERIES_KEY, FileRejected, Issue, _utc, read_csv

COLUMNS = ("series_id", "name", "target_date", "value", "issued_at")
NAME = re.compile(r"^[a-z][a-z0-9_]{0,47}$")


@dataclass(frozen=True)
class Vintage:
    series_key: str
    name: str
    target_date: date
    value: float
    issued_at: datetime


@dataclass
class ParsedCovariates:
    rows: list[Vintage] = field(default_factory=list)
    issues: list[Issue] = field(default_factory=list)
    rows_total: int = 0


def parse_covariates(raw: bytes, max_rows: int) -> ParsedCovariates:
    columns, records = read_csv(raw)
    if tuple(columns) != COLUMNS:
        raise FileRejected("schema", f"expected columns {', '.join(COLUMNS)}")
    out = ParsedCovariates()
    seen: set[tuple[str, str, date, datetime]] = set()
    for n, row in enumerate(records, start=2):
        out.rows_total += 1
        if out.rows_total > max_rows:
            raise FileRejected("too_many_rows", f"more than {max_rows} rows")
        try:
            if None in row or None in row.values():
                raise ValueError("wrong column count")
            v = Vintage(row["series_id"], row["name"], date.fromisoformat(row["target_date"]),
                        float(row["value"]), _utc(row["issued_at"]))  # fmt: skip
            if not (SERIES_KEY.match(v.series_key) and NAME.match(v.name)):
                raise ValueError("invalid series_id or covariate name")
            if not math.isfinite(v.value):
                raise ValueError("value must be finite")
            key = (v.series_key, v.name, v.target_date, v.issued_at)
            if key in seen:
                raise ValueError("two values for the same series, name, target and issue time")
            seen.add(key)
            out.rows.append(v)
        except ValueError as e:
            out.issues.append(Issue("error", "invalid_row", str(e), row_number=n))
    return out
