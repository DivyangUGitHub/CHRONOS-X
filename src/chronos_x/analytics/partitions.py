"""Immutable Parquet copies of snapshots for offline analysis, one file per series.

A partition set is written beside its final place and renamed once complete, manifest included, so a
reader sees all of it or nothing. DuckDB may open files of that one folder only.
"""

import hashlib
import json
import secrets
from datetime import date
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq
from sqlalchemy.orm import Session

from chronos_x.core.settings import get_settings
from chronos_x.db import repositories as repo
from chronos_x.db.models import Snapshot
from chronos_x.ingestion.revisions import snapshot_digest

SCHEMA = pa.schema([("series", pa.string()), ("period", pa.date32()), ("revision", pa.int64()),
                    ("value", pa.float64()), ("censored", pa.bool_()),
                    ("visible_at", pa.timestamp("us", tz="UTC"))])  # fmt: skip


def write(s: Session, snap: Snapshot) -> Path:
    folder = get_settings().data_dir / "partitions" / str(snap.tenant_id) / str(snap.id)
    if folder.exists():
        return folder
    rows: dict[str, list[dict[str, Any]]] = {}
    for (key, period), (rev, value, censored, at) in sorted(
        repo.snapshot_points(s, snap.tenant_id, snap.id).items()
    ):
        rows.setdefault(key, []).append({"series": key, "period": period, "revision": rev, "value": value,
                                         "censored": censored, "visible_at": at})  # fmt: skip
    tmp = folder.with_name(f".{snap.id}-{secrets.token_hex(4)}")
    tmp.mkdir(parents=True)
    files = {}
    for i, part in enumerate(rows.values()):  # series keys are untrusted, so never file names
        path = tmp / f"part-{i:04d}.parquet"
        pq.write_table(pa.Table.from_pylist(part, SCHEMA), path)
        files[path.name] = hashlib.sha256(path.read_bytes()).hexdigest()
    manifest = {"snapshot_id": str(snap.id), "digest": snap.digest, "cutoff": snap.cutoff.isoformat(),
                "rows": snap.row_count, "files": files}  # fmt: skip
    (tmp / "manifest.json").write_text(json.dumps(manifest, indent=2))
    tmp.rename(folder)
    return folder


def connect(folder: Path) -> duckdb.DuckDBPyConnection:
    """DuckDB with a view named `demand`, after checking every file against the manifest."""
    manifest = json.loads((folder / "manifest.json").read_text())
    for name, want in manifest["files"].items():
        if hashlib.sha256((folder / name).read_bytes()).hexdigest() != want:
            raise ValueError(f"{name} does not match the manifest")
    db = duckdb.connect()
    root = folder.resolve().as_posix().replace("'", "''")
    db.execute(f"SET allowed_directories=['{root}/']")
    db.execute("SET enable_external_access=false")
    db.execute(f"CREATE VIEW demand AS SELECT * FROM read_parquet('{root}/part-*.parquet')")  # noqa: S608
    cells: dict[tuple[str, date], tuple[int, float]] = {
        (k, p): (r, v)
        for k, p, r, v in db.execute(
            "SELECT series, period, revision, value FROM demand"
        ).fetchall()
    }
    if snapshot_digest(cells) != manifest["digest"]:
        raise ValueError("partition rows do not reproduce the snapshot digest")
    return db


SUMMARY = """
SELECT series, count(*) AS days, date_diff('day', min(period), max(period)) + 1 - count(*) AS missing,
       round(avg(value), 1) AS mean, quantile_cont(value, 0.5) AS p50, quantile_cont(value, 0.9) AS p90,
       round(avg(censored::INT), 3) AS sold_out_share, count(*) FILTER (revision > 1) AS corrected
FROM demand GROUP BY series ORDER BY series"""
