"""The files in contracts/ are what the code enforces today."""

import json
from pathlib import Path

from chronos_x import contracts

ROOT = Path(__file__).resolve().parents[2] / "contracts"


def test_contract_files_match_the_code() -> None:
    for name, body in contracts.build().items():
        current = (ROOT / name).read_text(encoding="utf-8")
        assert json.loads(current) == json.loads(body), f"{name} is stale: run `chronos contracts`"


def test_every_required_route_exists() -> None:
    paths = json.loads((ROOT / "openapi.json").read_text(encoding="utf-8"))["paths"]
    have = {(m.upper(), p.removeprefix("/api/v1")) for p, ops in paths.items() for m in ops}
    want = """GET /me|POST /sessions/logout|POST /imports|GET /imports/{import_id}/issues|POST /events/batch
|POST /replays|GET /series|GET /series/{series_id}/profile|POST /snapshots|GET /snapshots/{snapshot_id}/lineage
|POST /backtests|POST /training|POST /forecasts|GET /runs|GET /runs/{run_id}|GET /runs/{run_id}/events
|POST /runs/{run_id}/cancel|GET /forecasts/{run_id}/points|GET /runs/{run_id}/metrics|POST /scenarios|POST /plans
|GET /plans/{plan_id}/explain|POST /experiments|GET /experiments/{run_id}/results|POST /outcomes|GET /drift
|POST /challengers|GET /models|POST /models/{version_id}/propose|POST /approvals|POST /models/{version_id}/rollback
|POST /exports|GET /exports/{export_id}/download|GET /audit"""
    missing = {tuple(x.split()) for x in want.replace("\n", "").split("|")} - have
    assert not missing
