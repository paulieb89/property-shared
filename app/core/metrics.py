"""Prometheus metrics for HTTP traffic and metrics endpoint."""

from __future__ import annotations

import os
import time

from fastapi import FastAPI, Request
from fastapi.responses import Response
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest
from starlette.types import ASGIApp, Message, Receive, Scope, Send

# The MCP-layer counters that used to live here (tool calls, duration, client
# connections) moved to mcpfleet-obs via install(mcp, prefix="property_shared")
# in app/mcp/server.py — same metric names, richer labels, one code path.

HTTP_REQUESTS_TOTAL = Counter(
    "property_shared_http_requests_total",
    "Total HTTP requests handled by property-shared.",
    labelnames=("surface", "route", "method", "status", "status_class"),
)

HTTP_REQUEST_DURATION_SECONDS = Histogram(
    "property_shared_http_request_duration_seconds",
    "HTTP request duration in seconds for property-shared.",
    labelnames=("surface", "route", "method", "status_class"),
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60),
)


def _surface(path: str) -> str:
    if path in {"/metrics", "/health", "/v1/health"}:
        return "infra"
    if path == "/mcp" or path.startswith("/mcp/"):
        return "mcp_proxy"
    if path.startswith("/v1/"):
        return "api"
    return "web"


def _route_label(request: Request, surface: str) -> str:
    route = request.scope.get("route")
    route_path = getattr(route, "path", None)
    if isinstance(route_path, str) and route_path:
        return route_path

    if surface == "mcp_proxy":
        return "/mcp"
    if surface == "api":
        return "/v1/<unmatched>"
    if surface == "infra":
        return "/infra"
    return "/web"


class HTTPMetricsMiddleware:
    """ASGI middleware that records low-cardinality HTTP metrics."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")
        if path == "/metrics":
            await self.app(scope, receive, send)
            return

        surface = _surface(path)
        method = scope.get("method", "GET")

        start = time.perf_counter()
        status_code = 500

        async def send_wrapper(message: Message) -> None:
            nonlocal status_code
            if message.get("type") == "http.response.start":
                status_code = int(message.get("status", 500))
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            elapsed = time.perf_counter() - start
            status = str(status_code)
            status_class = f"{status_code // 100}xx"

            request = Request(scope)
            route = _route_label(request, surface)

            HTTP_REQUESTS_TOTAL.labels(
                surface=surface,
                route=route,
                method=method,
                status=status,
                status_class=status_class,
            ).inc()
            HTTP_REQUEST_DURATION_SECONDS.labels(
                surface=surface,
                route=route,
                method=method,
                status_class=status_class,
            ).observe(elapsed)


def setup_metrics(app: FastAPI) -> None:
    """Expose /metrics endpoint backed by the global prometheus-client registry."""

    @app.get("/metrics", include_in_schema=False)
    async def metrics_endpoint() -> Response:
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


METRICS_PORT_ENV = "METRICS_PORT"
_private_server_started = False


def start_private_metrics_server() -> int | None:
    """Serve /metrics on the private METRICS_PORT, once per process (#101).

    The public app has no /metrics route: the old one exposed client names and
    per-caller IP hashes to anyone. Fly scrapes the port named in fly.toml's
    [metrics] section over its private network; [http_service] exposes only the
    app port, so this port is never reachable from the public edge. Unset (local
    runs, tests), nothing starts. Returns the port started, else None.
    """
    global _private_server_started
    raw = os.environ.get(METRICS_PORT_ENV, "").strip()
    if not raw or _private_server_started:
        return None
    port = int(raw)
    from prometheus_client import start_http_server

    start_http_server(port)
    _private_server_started = True
    return port
