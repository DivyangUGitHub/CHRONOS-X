"""Hostile files end as recorded rejections: no active rows, no file outside the raw store."""

import io
import json
import zipfile
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from sqlalchemy import func, select

from chronos_x.core.settings import get_settings
from chronos_x.db.models import Observation
from chronos_x.db.session import owner_transaction
from chronos_x.fixtures.generate import CSV_COLUMNS
from tests.conftest import DATA_DIR

pytestmark = pytest.mark.postgres
HEADER = ",".join(CSV_COLUMNS)
ROW = "x{0},evil-{0},2025-04-01,2025-04-01T10:30:00Z,2025-04-02T06:00:00Z,1,5,portions,false,t"


def _zip() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("a.csv", HEADER)
    return buf.getvalue()


def _parquet(columns: dict[str, Any]) -> bytes:
    buf = io.BytesIO()
    pq.write_table(pa.table(columns), buf, compression="zstd")
    return buf.getvalue()


def _count() -> int:
    with owner_transaction() as s:
        return s.scalar(select(func.count()).select_from(Observation)) or 0


@pytest.mark.parametrize("name,raw", [
    ("archive.csv", _zip()),
    ("program.csv", b"MZ\x90\x00" + bytes(200)),
    ("nul.csv", (HEADER + "\n" + ROW.format(1)).encode().replace(b"evil", b"ev\x00l")),
    ("latin.csv", (HEADER + "\n").encode() + "é".encode("latin-1") * 40),
    ("columns.csv", (HEADER + ",extra\n").encode()),
    ("fake.parquet", b"PAR1" + bytes(64) + b"PAR1"),
    ("nested.parquet", _parquet({c: [[["deep"]]] for c in CSV_COLUMNS})),
    ("wide.parquet", _parquet({f"c{i}": [1] for i in range(3000)})),
], ids=lambda v: v if isinstance(v, str) else "")  # fmt: skip
def test_hostile_content_leaves_no_active_rows(north: Any, name: str, raw: bytes) -> None:
    before = _count()
    r = north.post("/imports", files={"file": (name, raw, "application/octet-stream")})
    assert r.status_code in (201, 415, 422), r.text
    if r.status_code == 201:
        assert r.json()["status"] == "rejected"
        assert north.get(f"/imports/{r.json()['id']}/issues").json()["issues"]
    assert _count() == before


@pytest.mark.parametrize("name", ["x.exe", "x.csv.gz", "x.pkl", "x.joblib", "x.xlsm", "x"])
def test_other_formats_are_refused(north: Any, name: str) -> None:
    r = north.post("/imports", files={"file": (name, b"data", "application/octet-stream")})
    assert r.status_code == 415


def test_a_parquet_bomb_is_stopped_by_the_row_limit(north: Any, monkeypatch: Any) -> None:
    monkeypatch.setattr(get_settings(), "max_upload_rows", 1000)
    raw = _parquet({c: pa.array(["0"] * 2_000_000).dictionary_encode() for c in CSV_COLUMNS})
    assert len(raw) < 200_000  # tiny on disk
    r = north.post("/imports", files={"file": ("bomb.parquet", raw, "application/octet-stream")})
    assert r.json()["status"] == "rejected" and r.json()["rows_accepted"] == 0


def test_client_names_are_never_paths(north: Any) -> None:
    raw = (HEADER + "\n" + ROW.format(9)).encode()
    r = north.post("/imports", files={"file": ("../../../escape.csv", raw, "text/csv")})
    assert r.status_code == 201 and r.json()["filename"] == "escape.csv"
    root = DATA_DIR.resolve()
    assert not list(root.parent.glob("escape.csv")) and not list(root.rglob("escape*"))


def test_deeply_nested_events_are_refused(north: Any) -> None:
    deep = "[" * 100_000 + "]" * 100_000
    r = north.post("/events/batch", content=deep, headers={"content-type": "application/json"})
    assert r.status_code in (400, 422), r.text[:200]
    r = north.post("/events/batch", json={"events": [json.loads("[" * 50 + "]" * 50)]})
    assert r.status_code == 422


def test_a_mapped_upload_is_stored_with_its_mapping_and_replays(north: Any, login: Any) -> None:
    row = ROW.format(77).replace("evil", "mapped")
    raw = (HEADER.replace("series_id", "Hotel") + ",note\n" + row + ",x").encode()
    file = {"file": ("theirs.csv", raw, "text/csv")}
    before = len(north.get("/imports").json())
    guess = north.post("/imports/preview", files=file).json()
    assert guess["suggested"]["series_id"] is None and guess["rows"][0]["Hotel"] == "mapped-77"
    assert len(north.get("/imports").json()) == before  # a preview stores nothing

    plain = north.post("/imports", files=file).json()
    assert plain["status"] == "rejected"
    mapping = {c: c for c in CSV_COLUMNS} | {"series_id": "Hotel"}
    done = north.post("/imports", files=file, data={"mapping": json.dumps(mapping)}).json()
    assert (done["status"], done["rows_accepted"]) == ("accepted", 1), done
    assert done["mapping"] == mapping
    assert north.post("/replays", json={}).json()["match"]

    for bad in ("{", "[]", json.dumps({"series_id": "Hotel"}), json.dumps(mapping | {"x": "y"})):
        assert north.post("/imports", files=file, data={"mapping": bad}).status_code == 422
    fake = {"file": ("fake.parquet", b"PAR1" + bytes(64) + b"PAR1", "application/octet-stream")}
    assert north.post("/imports/preview", files=fake).status_code == 422
    viewer = login("viewer@northwind.demo")
    assert viewer.post("/imports/preview", files=file).status_code == 403
