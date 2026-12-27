"""MLflow tracking and registry in a private local SQLite store.

PostgreSQL holds the governed state (versions, approvals, the champion alias). MLflow mirrors
parameters, metrics, digests and aliases for experiment browsing, so its failure never blocks or
decides a promotion. Tags carry identifiers only, never data or credentials.
"""

import logging
import os
from typing import Any

from chronos_x.core.settings import get_settings

log = logging.getLogger("chronos.mlflow")


def _client() -> Any:
    os.environ.setdefault("MLFLOW_DISABLE_TELEMETRY", "true")
    os.environ.setdefault("DO_NOT_TRACK", "true")
    from mlflow.tracking import MlflowClient

    root = get_settings().data_dir / "mlflow"
    root.mkdir(parents=True, exist_ok=True)
    return MlflowClient(f"sqlite:///{(root / 'mlflow.db').as_posix()}")


def _experiment(c: Any, name: str) -> str:
    found = c.get_experiment_by_name(name)
    if found:
        return found.experiment_id
    root = (get_settings().data_dir / "mlflow" / "artifacts").as_uri()
    return c.create_experiment(name, artifact_location=root)


def log_training(
    tenant: str, name: str, params: dict[str, Any], metrics: dict[str, float], tags: dict[str, str],
    manifest: dict[str, Any],
) -> str | None:  # fmt: skip
    """Log one training run and register it. Returns the MLflow run id, or None if tracking failed."""
    try:
        c = _client()
        run = c.create_run(_experiment(c, f"chronos/{tenant}"), run_name=name, tags=tags)
        rid = run.info.run_id
        for k, v in params.items():
            c.log_param(rid, k, v)
        for k, m in metrics.items():
            c.log_metric(rid, k, m)
        c.log_dict(rid, manifest, "manifest.json")
        c.set_terminated(rid)
        registered = f"chronos-{tenant}"
        if not c.search_registered_models(f"name = '{registered}'"):
            c.create_registered_model(registered)
        c.create_model_version(registered, run.info.artifact_uri, rid, tags=tags)
        return rid
    except Exception:
        log.exception("MLflow logging failed; the PostgreSQL record is unaffected")
        return None


def set_alias(tenant: str, alias: str, mlflow_run_id: str | None) -> bool:
    if not mlflow_run_id:
        return False
    try:
        c = _client()
        found = c.search_model_versions(f"run_id = '{mlflow_run_id}'")
        if not found:
            return False
        c.set_registered_model_alias(f"chronos-{tenant}", alias, found[0].version)
        return True
    except Exception:
        log.exception("MLflow alias update failed; the PostgreSQL alias is authoritative")
        return False
