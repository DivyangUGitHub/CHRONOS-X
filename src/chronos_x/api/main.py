import hmac
import logging
import time
import uuid

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from chronos_x.api.routes import (
    admin,
    decisions,
    imports,
    laboratory,
    registry,
    runs,
    series,
    sessions,
)
from chronos_x.core.errors import ApiError
from chronos_x.core.settings import ROOT, get_settings
from chronos_x.db.session import engine
from chronos_x.observability import metrics
from chronos_x.observability.tracing import tracer

log = logging.getLogger("chronos.api")
access = logging.getLogger("chronos.access")
WEB_DIST = ROOT / "apps" / "web" / "dist"

CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
       "connect-src 'self'; font-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")  # fmt: skip


def create_app() -> FastAPI:
    get_settings()  # fail fast on unsafe configuration (e.g. demo auth in production)
    app = FastAPI(
        title="CHRONOS X", version="0.1.0", docs_url="/api/docs", openapi_url="/api/v1/openapi.json"
    )

    @app.middleware("http")
    async def trace_and_headers(request: Request, call_next):  # type: ignore[no-untyped-def]
        request.state.trace_id = uuid.uuid4().hex
        t0 = time.perf_counter()
        with tracer.start_as_current_span("http", attributes={"chronos.trace_id": request.state.trace_id}) as span:  # fmt: skip
            try:
                response: Response = await call_next(request)
            except OperationalError:
                log.exception("database unavailable")
                response = _error(
                    request, ApiError(503, "unavailable", "database unavailable", retryable=True)
                )
            # The template, not the URL: identifiers and query strings stay out of metrics and logs.
            route = getattr(request.scope.get("route"), "path", "unmatched")
            span.update_name(f"{request.method} {route}")
            span.set_attribute("http.response.status_code", response.status_code)
        seconds = time.perf_counter() - t0
        metrics.REQUESTS.labels(request.method, route, response.status_code).observe(seconds)
        access.info("%s %s %s %.0fms trace=%s", request.method, route, response.status_code, seconds * 1000,
                    request.state.trace_id)  # fmt: skip
        response.headers["x-trace-id"] = request.state.trace_id
        response.headers["content-security-policy"] = CSP
        response.headers["x-content-type-options"] = "nosniff"
        response.headers["x-frame-options"] = "DENY"
        response.headers["referrer-policy"] = "no-referrer"
        if request.url.path.startswith("/api/"):
            response.headers["cache-control"] = "no-store"
        return response

    def _error(request: Request, e: ApiError) -> JSONResponse:
        if e.status in (401, 403, 404, 429):
            metrics.DENIED.labels(e.code).inc()
        return JSONResponse(
            e.body(getattr(request.state, "trace_id", "")), e.status, headers=e.headers
        )

    app.add_exception_handler(ApiError, _error)  # type: ignore[arg-type]

    @app.exception_handler(RequestValidationError)
    async def _validation(request: Request, exc: RequestValidationError) -> JSONResponse:
        fields = {
            ".".join(str(x) for x in err["loc"][1:]) or "body": err["msg"] for err in exc.errors()
        }
        return _error(
            request, ApiError(422, "validation", "request validation failed", field_errors=fields)
        )

    @app.get("/health", include_in_schema=False)
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/ready", include_in_schema=False)
    def ready() -> JSONResponse:
        try:
            with engine().connect() as c:
                c.execute(text("SELECT 1"))
        except OperationalError:
            return JSONResponse({"status": "unavailable"}, 503)
        return JSONResponse({"status": "ready"})

    @app.get("/metrics", include_in_schema=False)
    def scrape(request: Request) -> Response:
        want = get_settings().metrics_token
        got = request.headers.get("authorization", "").removeprefix("Bearer ")
        if not want or not hmac.compare_digest(got.encode(), want.encode()):
            return _error_plain(404)
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    for r in (sessions.router, imports.router, series.router, runs.router, decisions.router,
              laboratory.router, registry.router, admin.router):  # fmt: skip
        app.include_router(r, prefix="/api/v1")

    if WEB_DIST.is_dir():  # same-origin gateway: the built client is served by the API
        app.mount("/assets", StaticFiles(directory=WEB_DIST / "assets"), name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        def spa(path: str) -> Response:
            if path.startswith("api/"):
                return _error_plain(404)
            f = (WEB_DIST / path).resolve()
            if path and f.is_file() and f.is_relative_to(WEB_DIST.resolve()):
                return FileResponse(f)
            return FileResponse(WEB_DIST / "index.html")

    return app


def _error_plain(status: int) -> Response:
    return JSONResponse({"error": {"code": "not_found", "message": "not found"}}, status)


app = create_app()
