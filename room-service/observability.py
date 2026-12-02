"""Drop-in observability for our FastAPI services (implements docs/CONTRACT.md sections 2, 4, 5).

Copy this file into your service next to main.py, then:

    from observability import setup_observability, correlation_headers, log

    app = FastAPI()
    setup_observability(app, "booking-service")   # must equal the compose service name

That gives you, with no other code:
  - GET /health  -> {"status": "ok"}
  - GET /metrics -> Prometheus metrics (Grafana dashboard depends on these)
  - X-Correlation-ID read from the request (or generated), returned on the response
  - JSON logs on stdout, one per line, with the correlation ID filled in automatically
  - one log line per request (method, path, status, duration_ms), WARNING for 4xx, ERROR for 5xx
  - unhandled exceptions logged with traceback and turned into a 500

When calling another service, forward the ID:

    httpx.get(f"{STUDENT_SERVICE_URL}/students/{sid}", headers=correlation_headers())

Log from anywhere with the shared logger; the correlation ID is added for you:

    log.warning("booking rejected: slot not available", extra={"fields": {"room_id": room_id}})

Requirements: fastapi, prometheus-fastapi-instrumentator (and httpx if you call other services).
Run uvicorn with --no-access-log (this module logs requests itself, in JSON).
"""
import contextvars
import json
import logging
import sys
import time
import uuid
from datetime import datetime, timezone

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from prometheus_fastapi_instrumentator import Instrumentator

HEADER = "X-Correlation-ID"
_SKIP_REQUEST_LOG = ("/health", "/metrics")
_correlation_id = contextvars.ContextVar("correlation_id", default="-")

log = logging.getLogger("app")


def get_correlation_id() -> str:
    """The current request's correlation ID ("-" outside a request)."""
    return _correlation_id.get()


def correlation_headers() -> dict:
    """Headers to pass on every service-to-service call."""
    return {HEADER: get_correlation_id()}


class _JsonFormatter(logging.Formatter):
    def __init__(self, service: str):
        super().__init__()
        self.service = service

    def format(self, record: logging.LogRecord) -> str:
        ts = datetime.fromtimestamp(record.created, timezone.utc)
        data = {
            "timestamp": ts.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
            "level": record.levelname,
            "service": self.service,
            "correlation_id": getattr(record, "correlation_id", None) or get_correlation_id(),
            "message": record.getMessage(),
        }
        data.update(getattr(record, "fields", None) or {})
        if record.exc_info:
            data["exception"] = self.formatException(record.exc_info)
        return json.dumps(data, default=str)


def _configure_logging(service: str) -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(_JsonFormatter(service))
    # Our logger plus uvicorn's own, so startup/error lines are JSON too.
    for name in ("app", "uvicorn", "uvicorn.error"):
        logger = logging.getLogger(name)
        logger.handlers = [handler]
        logger.setLevel(logging.INFO)
        logger.propagate = False
    # Request lines come from the middleware below; uvicorn's plain-text access log would duplicate them.
    logging.getLogger("uvicorn.access").disabled = True


def setup_observability(app: FastAPI, service: str) -> None:
    """Call once, right after creating the FastAPI app."""
    _configure_logging(service)

    # Keep the defaults: the dashboard expects grouped status codes ("2xx", "4xx", "5xx")
    # and route templates as the handler label.
    Instrumentator().instrument(app).expose(app, include_in_schema=False)

    @app.get("/health", include_in_schema=False)
    def health():
        return {"status": "ok"}

    @app.middleware("http")
    async def correlation_and_logging(request: Request, call_next):
        cid = request.headers.get(HEADER) or str(uuid.uuid4())
        token = _correlation_id.set(cid)
        start = time.perf_counter()
        try:
            try:
                response = await call_next(request)
            except Exception:
                log.exception("unhandled error")
                response = JSONResponse({"detail": "internal error"}, status_code=500)
            response.headers[HEADER] = cid
            if request.url.path not in _SKIP_REQUEST_LOG:
                status = response.status_code
                level = logging.ERROR if status >= 500 else logging.WARNING if status >= 400 else logging.INFO
                log.log(level, "request", extra={"fields": {
                    "method": request.method,
                    "path": request.url.path,
                    "status": status,
                    "duration_ms": round((time.perf_counter() - start) * 1000, 1),
                }})
            return response
        finally:
            _correlation_id.reset(token)
