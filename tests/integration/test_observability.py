import logging
from typing import Any

import pytest

from chronos_x.core.settings import get_settings
from tests.conftest import finished, submit

pytestmark = pytest.mark.postgres


def test_metrics_need_a_token_and_use_bounded_labels(
    north: Any, app: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from fastapi.testclient import TestClient

    c = TestClient(app)
    assert c.get("/metrics").status_code == 404
    monkeypatch.setattr(get_settings(), "metrics_token", "scrape-me")
    assert c.get("/metrics", headers={"authorization": "Bearer wrong"}).status_code == 404
    run = finished(north, submit(north))
    body = c.get("/metrics", headers={"authorization": "Bearer scrape-me"}).text
    assert 'route="/runs/{run_id}"' in body and run["id"] not in body
    assert "northwind" not in body and "hotel-02" not in body
    assert 'chronos_jobs_total{kind="forecast",state="SUCCEEDED"}' in body
    assert "chronos_late_rows_total" in body


def test_logs_hold_no_credentials_or_rows(
    app: Any, seeded: dict[str, Any], caplog: pytest.LogCaptureFixture
) -> None:
    from fastapi.testclient import TestClient

    caplog.set_level(logging.DEBUG)
    email = "viewer@northwind.demo"
    c = TestClient(app)
    password = seeded[email]["password"]
    r = c.post("/api/v1/sessions", json={"email": email, "password": password})
    c.post("/api/v1/sessions", json={"email": email, "password": "wrong-secret-value"})
    c.get("/api/v1/series?token=query-secret")
    logged = "\n".join(x.getMessage() for x in caplog.records if x.name.startswith("chronos"))
    assert "POST /sessions 200" in logged and "trace=" in logged
    token = c.cookies.jar.__iter__().__next__().value or "missing"
    for secret in (password, "wrong-secret-value", "query-secret", r.json()["csrf_token"], token):
        assert secret not in logged


def test_spans_record_the_route_template(app: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi.testclient import TestClient
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    out, provider = InMemorySpanExporter(), TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(out))
    monkeypatch.setattr("chronos_x.api.main.tracer", provider.get_tracer("t"))
    TestClient(app).get("/api/v1/me")
    (span,) = out.get_finished_spans()
    assert span.name == "GET /me"
    assert span.attributes and span.attributes["http.response.status_code"] == 401
