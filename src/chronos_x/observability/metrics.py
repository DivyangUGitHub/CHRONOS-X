"""Prometheus metrics. Labels are bounded: route templates, kinds and states, never people or tenants."""

from prometheus_client import Counter, Histogram

REQUESTS = Histogram("chronos_request_seconds", "API latency", ["method", "route", "status"])
DENIED = Counter("chronos_denied_total", "Refused requests", ["code"])
JOBS = Counter("chronos_jobs_total", "Finished jobs", ["kind", "state"])
JOB_SECONDS = Histogram("chronos_job_seconds", "Job run time", ["kind"],
                        buckets=(1, 5, 15, 60, 300, 900, 3600))  # fmt: skip
JOB_WAIT = Histogram("chronos_job_wait_seconds", "Age of a job when a worker claims it", ["kind"],
                     buckets=(1, 5, 15, 60, 300, 900, 3600))  # fmt: skip
SOLVER = Counter("chronos_solver_total", "Allocation solves", ["status"])
ALIAS = Counter("chronos_alias_changes_total", "Champion alias decisions", ["outcome"])
DRIFT = Counter("chronos_drift_signals_total", "Signals raised by monitoring runs", ["detector"])
INGEST = Counter("chronos_ingest_rows_total", "Rows received", ["outcome"])
LATE = Counter("chronos_late_rows_total", "Accepted rows visible over 48 h after their event")
