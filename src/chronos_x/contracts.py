"""Published contracts, generated from the code that enforces them."""

import json
from typing import Any

from chronos_x.fixtures.generate import CSV_COLUMNS
from chronos_x.ingestion.covariates import COLUMNS as COVARIATE_COLUMNS

DRAFT = "https://json-schema.org/draft/2020-12/schema"
INSTANT = {"type": "string", "format": "date-time", "description": "ISO 8601 with an explicit zone"}
EVENT: dict[str, Any] = {
    "event_id": {"type": "string", "minLength": 1, "description": "unique per source; a repeat with another body is quarantined"},
    "series_id": {"type": "string", "minLength": 1},
    "period": {"type": "string", "format": "date", "description": "local business date"},
    "event_at": INSTANT,
    "available_at": INSTANT | {"description": "when the source published this revision; never before event_at"},
    "revision": {"type": ["integer", "string"], "description": "integer from 1; the highest visible one wins"},
    "target": {"type": ["number", "string"], "description": "non-negative number, or DELETE to retract the period"},
    "unit": {"type": "string"},
    "censored": {"type": ["boolean", "string"], "description": "true when the site sold out: demand was at least this"},
    "source": {"type": "string"},
}  # fmt: skip


def build() -> dict[str, str]:
    from chronos_x.api.main import create_app

    event = {"$schema": DRAFT, "title": "Demand revision event", "type": "object", "properties": EVENT,
             "required": list(CSV_COLUMNS)}  # fmt: skip
    dataset = {
        "$schema": DRAFT, "title": "Import files",
        "description": "CSV (UTF-8, header row, columns in this order) or Parquet with the same names. The workspace comes from the session, never from the file.",
        "observations": {"columns": list(CSV_COLUMNS), "row": {"$ref": "event.schema.json"}},
        "covariates": {"columns": list(COVARIATE_COLUMNS),
                       "note": "one row per published value; issued_at decides which forecast may use it"},
    }  # fmt: skip
    digest = {"type": "string", "pattern": "^[0-9a-f]{64}$"}
    manifest = {
        "$schema": DRAFT, "title": "Signed model bundle manifest", "type": "object",
        "description": "manifest.sig is an Ed25519 signature over the exact bytes of manifest.json",
        "required": ["format", "feature_version", "members", "provenance", "files"],
        "properties": {
            "format": {"type": ["integer", "string"]}, "feature_version": {"type": "string"},
            "members": {"type": "object", "additionalProperties": {
                "type": "object", "required": ["slot", "model", "state", "seed", "max_lead", "start", "last", "exog"]}},
            "provenance": {"type": "object"},
            "files": {"type": "object", "additionalProperties": digest}},
    }  # fmt: skip
    out = {"openapi.json": create_app().openapi(), "event.schema.json": event,
           "dataset.schema.json": dataset, "manifest.schema.json": manifest}  # fmt: skip
    return {k: json.dumps(v, indent=1, ensure_ascii=False) + "\n" for k, v in out.items()}
