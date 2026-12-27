"""CHRONOS X command line. The scripts/*.ps1|sh wrappers call these subcommands."""

import argparse
import csv
import json
import logging
import os
import secrets
import sys
import time
import uuid
from collections.abc import Callable
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import yaml

from chronos_x.core.settings import ROOT, get_settings

DEMO_TABLES = ("export_requests", "scenarios", "metric_windows", "drift_events", "janus_transitions",
               "janus_state", "approvals", "model_aliases", "model_versions", "covariates",
               "stream_offsets", "plans", "forecasts", "run_metrics", "run_events", "runs", "snapshot_rows",
               "snapshots", "observations", "quality_issues", "imports", "sim_truth", "series",
               "sessions", "memberships", "audit_events", "identities", "tenants")  # fmt: skip


DEMO_USERS = {"analyst": "analyst", "viewer": "viewer", "engineer": "ml_engineer",
              "reviewer": "reviewer", "admin": "tenant_admin", "auditor": "auditor"}  # fmt: skip


def load_profile(name: str) -> dict[str, Any]:
    path = ROOT / "configs" / f"{name}.yaml"
    if not path.is_file():
        sys.exit(f"unknown profile {name!r}")
    return yaml.safe_load(path.read_text())


def seed(profile: str, seed_value: int | None, reset: bool) -> None:
    from sqlalchemy import select, text

    from chronos_x.auth.sessions import hash_password
    from chronos_x.db.models import Identity, Membership, Series, SimTruth, Tenant
    from chronos_x.db.session import owner_transaction
    from chronos_x.fixtures.generate import SMOKE_TENANTS, generate, local_tenants

    cfg = load_profile(profile)
    rng_seed = cfg["seed"] if seed_value is None else seed_value
    start = cfg["start"] if isinstance(cfg["start"], date) else date.fromisoformat(cfg["start"])
    specs = SMOKE_TENANTS if profile == "smoke" else local_tenants(cfg["days"])
    data = generate(rng_seed, cfg["days"], start, specs)
    out_dir = get_settings().data_dir / "seed"
    out_dir.mkdir(parents=True, exist_ok=True)
    creds: dict[str, dict[str, str]] = {}
    with owner_transaction() as s:
        existing = s.scalars(select(Tenant)).all()
        if any(not t.simulation for t in existing):
            sys.exit("refusing to seed: a non-simulation tenant exists (real storage)")
        cred_path = get_settings().data_dir / "demo_credentials.json"
        if existing and not reset and cred_path.is_file():
            creds = json.loads(cred_path.read_text())
        for table in DEMO_TABLES if existing and reset else ():
            # Only reached when every tenant carries the disposable simulation marker.
            s.execute(text(f"DELETE FROM {table}"))  # noqa: S608 - constant table names
        kept = {} if reset else {t.slug: t for t in existing}
        for spec in specs:
            _write_samples(spec.slug, data[spec.slug], out_dir)
            t = kept.get(spec.slug)
            if t is None:
                t = Tenant(slug=spec.slug, name=spec.name, simulation=True,
                           sim_date=start + timedelta(cfg["sim_start_day"]))  # fmt: skip
                s.add(t)
                s.flush()
            have = {x.key: x for x in s.scalars(select(Series).where(Series.tenant_id == t.id))}
            for sd in data[spec.slug]:
                region = {"region": sd.region}
                if sd.key in have:  # an existing demo keeps its data and gains only what is missing
                    have[sd.key].dimensions = region | have[sd.key].dimensions
                    continue
                ser = Series(tenant_id=t.id, key=sd.key, unit="portions", timezone=sd.timezone,
                             dimensions=region)  # fmt: skip
                s.add(ser)
                s.flush()
                s.add_all(SimTruth(tenant_id=t.id, series_id=ser.id, period=p, latent_demand=d)
                          for p, d in sd.truth)  # fmt: skip
            for user, role in DEMO_USERS.items():
                email = f"{user}@{spec.slug}.demo"
                if s.scalar(select(Identity.id).where(Identity.email == email)):
                    continue
                pw = secrets.token_urlsafe(12)
                ident = Identity(email=email, display_name=f"{spec.name} {role}",
                                 password_hash=hash_password(pw))  # fmt: skip
                s.add(ident)
                s.flush()
                s.add(Membership(tenant_id=t.id, identity_id=ident.id, role=role))
                creds[email] = {"password": pw, "tenant": spec.slug, "role": role}
    cred_path.write_text(json.dumps(creds, indent=2))
    verb = "topped up" if kept else "seeded"
    print(f"{verb} {len(specs)} SYNTHETIC tenants (seed {rng_seed}); sample files in "
          f"{out_dir}; local demo credentials written to {cred_path} (not printed)")  # fmt: skip


def _write_samples(slug: str, data: list[Any], out_dir: Path) -> None:
    from chronos_x.fixtures.generate import CSV_COLUMNS, injected_errors
    from chronos_x.ingestion.covariates import COLUMNS

    rows = [e for sd in data for e in sd.events] + injected_errors(data[0].key)
    covariates = [c for sd in data for c in sd.covariates]
    for name, columns, items in ((slug, CSV_COLUMNS, rows), (f"{slug}-covariates", COLUMNS, covariates)):  # fmt: skip
        with (out_dir / f"{name}.csv").open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=columns, lineterminator="\n")
            w.writeheader()
            w.writerows(items)


def init_env() -> None:
    """Create .env with fresh secrets, or add keys an older .env lacks. Prints key names, never values."""
    path = ROOT / ".env"
    have = dict(line.split("=", 1) for line in path.read_text().splitlines()
                if "=" in line and not line.startswith("#")) if path.is_file() else {}  # fmt: skip
    secret = {k: secrets.token_urlsafe(24) for k in ("change-me-metrics", "change-me-app", "change-me-worker", "change-me")}  # fmt: skip
    if not have and path.is_file():
        sys.exit(".env exists but holds no settings; move it away first")
    out, added = [], []
    for line in (ROOT / ".env.example").read_text().splitlines():
        key = line.split("=", 1)[0]
        if have and (key in have or "=" not in line or line.startswith("#")):
            continue
        for mark, value in secret.items():  # longest marks first
            line = line.replace(mark, value)
        out.append(line)
        added.append(key) if "=" in line and not line.startswith("#") else None
    if out:
        with path.open("a", encoding="utf-8", newline="\n") as f:
            f.write("\n".join(out) + "\n")
        path.chmod(0o600)
    get_settings.cache_clear()
    if (
        token := get_settings().metrics_token
    ):  # Prometheus reads it from a file, not from its config
        target = ROOT / "data" / "metrics_token"
        target.parent.mkdir(exist_ok=True)
        target.write_text(token)
    print(f".env: added {', '.join(added) or 'nothing'} (values not shown)")


Call = Callable[..., Any]


def _sign_in(base_url: str, email: str) -> Call:
    """A signed-in caller for the real HTTP API; any error ends the command."""
    import httpx

    creds = json.loads((get_settings().data_dir / "demo_credentials.json").read_text())
    c = httpx.Client(base_url=base_url, timeout=60)
    csrf = ""

    def call(method: str, path: str, headers: dict[str, str] | None = None, **kw: Any) -> Any:
        r = c.request(
            method, f"/api/v1{path}", headers={"x-csrf-token": csrf, **(headers or {})}, **kw
        )
        if r.status_code >= 400:
            sys.exit(f"{method} {path} -> {r.status_code} {r.text}")
        return r.json() if r.content else None

    if email not in creds:
        sys.exit(f"no demo account {email}; the accounts are in data/demo_credentials.json")
    csrf = call("POST", "/sessions", json={"email": email, "password": creds[email]["password"]})[
        "csrf_token"
    ]
    return call


def _finish(call: Call, path: str, body: dict[str, Any]) -> Any:
    run = call("POST", path, headers={"idempotency-key": f"cli-{uuid.uuid4()}"}, json=body)
    while run["state"] not in ("SUCCEEDED", "FAILED", "CANCELLED"):
        time.sleep(2)
        run = call("GET", f"/runs/{run['id']}")
        print(f"  run {run['state']}")
    if run["state"] != "SUCCEEDED":
        sys.exit(f"run ended {run['state']}: {run['error']}")
    return run


def _scores(models: dict[str, Any]) -> None:
    for m, v in models.items():
        print(
            f"  {m}: MAE {v['mae']:.1f}  WIS {v['wis']:.1f}  80% coverage {v['coverage_80']:.2f}  n={v['n']}"
        )


def train(base_url: str, email: str, model: str, budget: str) -> None:
    call = _sign_in(base_url, email)
    snap = call("POST", "/snapshots", json={})
    run = _finish(call, "/training", {"snapshot_id": snap["id"], "model": model, "budget": budget})
    print(json.dumps(run["result"], indent=2))


def evaluate(base_url: str, email: str, budget: str) -> None:
    call = _sign_in(base_url, email)
    snap = call("POST", "/snapshots", json={})
    run = _finish(call, "/backtests", {"snapshot_id": snap["id"], "budget": budget})
    _scores(run["result"]["models"])


def partitions(slug: str) -> None:
    from sqlalchemy import select

    from chronos_x.analytics.partitions import SUMMARY, connect, write
    from chronos_x.db.models import Snapshot, Tenant
    from chronos_x.db.session import owner_transaction

    with owner_transaction() as s:
        snap = s.scalar(select(Snapshot).join(Tenant, Tenant.id == Snapshot.tenant_id)
                        .where(Tenant.slug == slug).order_by(Snapshot.created_at.desc()).limit(1))  # fmt: skip
        if snap is None:
            sys.exit("no snapshot yet; run a forecast first")
        folder = write(s, snap)
    print(f"{folder}: digest verified")
    print(connect(folder).sql(SUMMARY))


def demo(base_url: str, email: str, horizon: int) -> None:
    """Headless §2 workflow over the real HTTP API."""
    cfg = load_profile("smoke")
    call = _sign_in(base_url, email)
    me = call("GET", "/me")
    ws = me["workspace"]
    print(f"signed in to {ws['name']} as {me['role']}; simulated date {ws['sim_date']}")
    if not call("GET", "/imports"):
        imp = call("POST", "/imports/sample")
        print(
            f"import {imp['status']}: {imp['rows_accepted']} accepted, {imp['rows_rejected']} rejected"
        )
        for i in call("GET", f"/imports/{imp['id']}/issues")["issues"][:8]:
            print(f"  [{i['severity']}] {i['code']}: {i['message']}")
    snap = call("POST", "/snapshots", json={})
    print(f"snapshot at {snap['cutoff']}: {snap['row_count']} rows, digest {snap['digest'][:12]}")
    run = _finish(call, "/forecasts",
                  {"snapshot_id": snap["id"], "horizon_days": horizon,
                   "backtest_origins": cfg["forecast"]["backtest_origins"]})  # fmt: skip
    _scores(run["result"]["models"])
    series = call("GET", "/series")["items"][0]
    target = (date.fromisoformat(ws["sim_date"]) + timedelta(1)).isoformat()
    body = {"run_id": run["id"], "series_id": series["id"], "target_date": target,
            "model": run["result"]["selected_by_backtest_wis"], "shortage_cost": cfg["costs"]["shortage"],
            "excess_cost": cfg["costs"]["excess"]}  # fmt: skip
    plan = call("POST", "/plans", json=body)
    print(f"plan {series['key']} {target} ({body['model']}): prepare {plan['chosen_qty']} "
          f"(alpha {plan['critical_ratio']:.3f}, expected loss {plan['expected_loss']:.0f})")  # fmt: skip
    adv = call("POST", "/simulation/advance")
    for p in adv["realized"]:
        o = p["outcome"]
        print(f"advanced to {adv['sim_date']}: {p['series_key']} demand {o['demand']} -> waste "
              f"{o['waste']}, shortage {o['shortage']}, loss {o['loss']} (SIMULATED)")  # fmt: skip


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="chronos")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sp = sub.add_parser("seed")
    sp.add_argument("--profile", default="smoke")
    sp.add_argument("--seed", type=int)
    sp.add_argument("--reset", action="store_true", help="rebuild the disposable simulation demo")
    hp = sub.add_parser("api")
    hp.add_argument("--port", type=int, default=8000)
    hp.add_argument(
        "--host", default="127.0.0.1", help="other addresses need an authenticated deployment"
    )
    wp = sub.add_parser("worker")
    wp.add_argument("--once", action="store_true")
    wp.add_argument("--crash-after-progress", type=int, help=argparse.SUPPRESS)
    dp = sub.add_parser("demo")
    dp.add_argument("--base-url", default="http://127.0.0.1:8000")
    dp.add_argument("--email", default="analyst@northwind.demo")
    dp.add_argument("--horizon", type=int, default=7)
    for name in ("benchmark", "drift-replay", "hierarchy"):
        sub.add_parser(name).add_argument("--profile", default="benchmark-smoke")
    for name in ("train", "evaluate"):  # the profile is the compute budget of the job
        tp = sub.add_parser(name, help=f"{name} through the running API and worker")
        tp.add_argument("--profile", default="local", choices=["smoke", "local"])
        tp.add_argument("--base-url", default="http://127.0.0.1:8000")
        tp.add_argument("--email", default="engineer@northwind.demo")
        if name == "train":
            tp.add_argument("--model", default="lightgbm")
    sub.add_parser("init-env", help="create .env or add missing keys")
    sub.add_parser("db-roles", help="create the runtime database roles from .env")
    for name in ("stream-enable", "stream-produce", "stream-consume"):
        kp = sub.add_parser(name)
        kp.add_argument("--tenant", required=True)
        if name == "stream-consume":
            kp.add_argument("--replay", action="store_true", help="receipt = stated availability")
            kp.add_argument("--until-idle", type=float, help="stop after this many quiet seconds")
    sub.add_parser("audit-checkpoint", help="write a signed digest of the audit trail")
    sub.add_parser("contracts", help="write contracts/*.json from the running code")
    ep = sub.add_parser("partitions", help="write the newest snapshot as Parquet and summarise it")
    ep.add_argument("--tenant", required=True)
    sub.add_parser("retention", help="delete raw files, sessions and exports past retention")
    xp = sub.add_parser("delete-workspace", help="erase one workspace permanently")
    xp.add_argument("--tenant", required=True)
    xp.add_argument("--confirm", required=True, help="repeat the workspace name")
    bp = sub.add_parser("backup")
    bp.add_argument("--keep", type=int, help="afterwards delete all but this many backups")
    rp = sub.add_parser("restore-test", help="restore a backup into a disposable database")
    rp.add_argument("--from", dest="source", help="backup directory; default: the newest")
    rp.add_argument("--run", help="forecast run to reproduce; default: the newest")
    a = ap.parse_args(argv)
    if a.cmd == "seed":
        seed(a.profile, a.seed, a.reset)
    elif a.cmd in ("benchmark", "drift-replay", "hierarchy"):
        from chronos_x.evaluation import benchmark, hierarchy, regimes

        study = {"benchmark": benchmark, "drift-replay": regimes, "hierarchy": hierarchy}[a.cmd]
        study.run(a.profile)
    elif a.cmd == "train":
        train(a.base_url, a.email, a.model, a.profile)
    elif a.cmd == "evaluate":
        evaluate(a.base_url, a.email, a.profile)
    elif a.cmd == "init-env":
        init_env()
    elif a.cmd == "db-roles":
        from chronos_x.db.roles import ensure_roles

        ensure_roles()
        print("runtime roles chronos_app and chronos_worker are ready")
    elif a.cmd == "stream-enable":
        from chronos_x.ingestion import kafka

        kafka.enable(a.tenant)
        kafka.ensure_topic(a.tenant)
        print(f"topic {kafka.topic_for(a.tenant)} is ready")
    elif a.cmd == "stream-produce":
        from chronos_x.ingestion import kafka

        n = kafka.produce_csv(a.tenant, get_settings().data_dir / "seed" / f"{a.tenant}.csv")
        print(f"produced {n} SYNTHETIC events, shuffled and with duplicates")
    elif a.cmd == "stream-consume":
        from chronos_x.ingestion import kafka

        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
        print(
            f"stored {kafka.consume(a.tenant, replay=a.replay, idle_seconds=a.until_idle)} messages"
        )
    elif a.cmd == "audit-checkpoint":
        from chronos_x.db.session import owner_transaction
        from chronos_x.observability import checkpoints

        with owner_transaction() as s:
            print(f"checkpoint through event {checkpoints.write(s)['through']}")
    elif a.cmd == "contracts":
        from chronos_x import contracts

        for name, body in contracts.build().items():
            (ROOT / "contracts" / name).write_text(body, encoding="utf-8", newline="\n")
        print("contracts written")
    elif a.cmd == "partitions":
        partitions(a.tenant)
    elif a.cmd == "retention":
        from chronos_x import ops

        print(json.dumps(ops.apply_retention(), indent=2))
    elif a.cmd == "delete-workspace":
        from chronos_x import ops

        if a.confirm != a.tenant:
            sys.exit("--confirm must repeat the workspace name")
        print(json.dumps(ops.delete_workspace(a.tenant), indent=2))
    elif a.cmd == "backup":
        from chronos_x import ops

        print(f"backup written to {ops.backup()}")
        if a.keep:
            print(f"removed old backups: {ops.prune_backups(a.keep) or 'none'}")
    elif a.cmd == "restore-test":
        from chronos_x import ops

        root = get_settings().data_dir / "backups"
        found = sorted(p for p in root.glob("*Z") if (p / "manifest.json").is_file())
        if not a.source and not found:
            sys.exit("no backup found; run scripts/backup first")
        report = ops.restore_test(Path(a.source) if a.source else found[-1], a.run)
        print(json.dumps(report, indent=2, default=str))
        sys.exit(report["status"] != "PASSED")
    elif a.cmd == "api":
        if a.host != "127.0.0.1" and get_settings().demo_auth:
            sys.exit(
                "demo sign-in is limited to loopback; configure OIDC and set CHRONOS_DEMO_AUTH=false"
            )
        import uvicorn

        from chronos_x.observability.tracing import setup_tracing

        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
        setup_tracing("chronos-api")

        uvicorn.run("chronos_x.api.main:app", host=a.host, port=a.port, access_log=False)
    elif a.cmd == "worker":
        # Resource cap: must be set before NumPy, OpenMP and torch are imported.
        for var in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
            os.environ.setdefault(var, str(get_settings().worker_threads))
        from chronos_x.worker.main import main as worker_main

        worker_main(once=a.once, crash_after_progress=a.crash_after_progress)
    elif a.cmd == "demo":
        demo(a.base_url, a.email, a.horizon)


if __name__ == "__main__":
    main()
