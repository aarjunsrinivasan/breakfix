"""Request instrumentation shared by every HTTP service in the stack.

* ``instrument_app``: server span + correlation id + access log for a FastAPI app.
* ``traced_request``: client span + W3C ``traceparent`` / ``x-correlation-id`` propagation
  for outbound httpx calls.
"""

from __future__ import annotations

import time
import uuid
from typing import Any

import httpx
import structlog
from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
from opentelemetry.propagate import extract, inject
from opentelemetry.trace import SpanKind, Status, StatusCode

from .logging import correlation_id_var, get_logger, service_var
from .tracing import tracer_for

CORRELATION_HEADER = "x-correlation-id"


def new_correlation_id() -> str:
    return f"corr-{uuid.uuid4().hex[:12]}"


def instrument_app(app: FastAPI, service: str) -> None:
    log = get_logger()

    @app.middleware("http")
    async def _observe(request: Request, call_next: Any) -> Response:
        corr = request.headers.get(CORRELATION_HEADER) or new_correlation_id()
        # Scope context to this request and restore it afterwards: in-process stacks run
        # several services in one task, so leaking context would mis-attribute log lines.
        svc_token = service_var.set(service)
        corr_token = correlation_id_var.set(corr)
        try:
            with structlog.contextvars.bound_contextvars(service=service, correlation_id=corr):
                return await _handle(request, call_next, corr)
        finally:
            service_var.reset(svc_token)
            correlation_id_var.reset(corr_token)

    async def _handle(request: Request, call_next: Any, corr: str) -> Response:
        tracer = tracer_for(service)
        started = time.perf_counter()
        with tracer.start_as_current_span(
            f"{request.method} {request.url.path}",
            context=extract(dict(request.headers)),
            kind=SpanKind.SERVER,
            attributes={
                "http.method": request.method,
                "url.path": request.url.path,
                "url.query": request.url.query,
                "correlation_id": corr,
            },
        ) as span:
            crashed = False
            try:
                response: Response = await call_next(request)
            except Exception as exc:
                crashed = True
                span.record_exception(exc)
                span.set_status(Status(StatusCode.ERROR, f"{type(exc).__name__}: {exc}"))
                span.set_attribute("http.status_code", 500)
                log.exception(
                    "unhandled_exception",
                    method=request.method,
                    path=request.url.path,
                    error_type=type(exc).__name__,
                    error=str(exc),
                )
                # Consistent error envelope; never leak internals to the client, but give
                # them the correlation id so support can find the stack trace in the logs.
                response = JSONResponse(
                    {"detail": {"message": "Internal server error", "correlation_id": corr}},
                    status_code=500,
                )
            route = request.scope.get("route")
            if route is not None and getattr(route, "path", None):
                span.update_name(f"{request.method} {route.path}")
            span.set_attribute("http.status_code", response.status_code)
            if response.status_code >= 500 and not crashed:
                span.set_status(Status(StatusCode.ERROR, f"HTTP {response.status_code}"))
            elapsed_ms = round((time.perf_counter() - started) * 1000, 1)
            log_fn = (
                log.error
                if response.status_code >= 500
                else (log.warning if response.status_code >= 400 else log.info)
            )
            log_fn(
                "http_request",
                method=request.method,
                path=request.url.path,
                query=request.url.query,
                status=response.status_code,
                duration_ms=elapsed_ms,
            )
            response.headers[CORRELATION_HEADER] = corr
            return response


async def traced_request(
    client: httpx.AsyncClient,
    service: str,
    method: str,
    url: str,
    *,
    span_name: str | None = None,
    **kwargs: Any,
) -> httpx.Response:
    """Perform an outbound call inside a CLIENT span, propagating trace + correlation ids."""
    log = get_logger()
    tracer = tracer_for(service)
    headers: dict[str, str] = dict(kwargs.pop("headers", None) or {})
    with tracer.start_as_current_span(
        span_name or f"{method} {url}",
        kind=SpanKind.CLIENT,
        attributes={"http.method": method, "http.url": url},
    ) as span:
        inject(headers)
        if (corr := correlation_id_var.get()) is not None:
            headers.setdefault(CORRELATION_HEADER, corr)
        started = time.perf_counter()
        try:
            response = await client.request(method, url, headers=headers, **kwargs)
        except httpx.HTTPError as exc:
            span.record_exception(exc)
            span.set_status(Status(StatusCode.ERROR, f"{type(exc).__name__}: {exc}"))
            log.error(
                "outbound_http_error",
                target=url,
                method=method,
                error_type=type(exc).__name__,
                error=str(exc),
                duration_ms=round((time.perf_counter() - started) * 1000, 1),
            )
            raise
        span.set_attribute("http.status_code", response.status_code)
        if response.status_code >= 400:
            span.set_status(Status(StatusCode.ERROR, f"HTTP {response.status_code}"))
        elapsed_ms = round((time.perf_counter() - started) * 1000, 1)
        log_fn = log.warning if response.status_code >= 400 else log.info
        fields: dict[str, Any] = {
            "target": url,
            "method": method,
            "status": response.status_code,
            "duration_ms": elapsed_ms,
        }
        if response.status_code >= 400:
            fields["response_body"] = response.text[:500]
            if "x-csrf-token" in response.headers:
                # Only "Required" is diagnostic; real token values are credentials.
                value = response.headers["x-csrf-token"]
                fields["response_x_csrf_token"] = value if value == "Required" else "[REDACTED]"
        log_fn("outbound_http", **fields)
        return response
