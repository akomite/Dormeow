from os import environ
from socket import getaddrinfo
from time import perf_counter

from fastapi import Request
from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram

REGISTRY = CollectorRegistry()
HTTP_REQUESTS = Counter(
    "dormeow_http_requests", "HTTP requests by route template and response status.",
    ("method", "route", "status"), registry=REGISTRY,
)
HTTP_LATENCY = Histogram(
    "dormeow_http_duration_seconds", "Time until the handler returns HTTP headers.",
    ("method", "route"), buckets=(.005, .01, .025, .05, .1, .25, .5, 1, 2.5, 5, 10),
    registry=REGISTRY,
)
READY = Gauge("dormeow_ready", "Backend readiness at scrape time.", registry=REGISTRY)
WS_ACTIVE = Gauge("dormeow_ws_connections", "Accepted finance WebSockets.", registry=REGISTRY)
WS_MESSAGES = Counter(
    "dormeow_ws_messages", "Finance WebSocket delivery attempts and drops.",
    ("result",), registry=REGISTRY,
)
WS_SEND = Histogram(
    "dormeow_ws_send_seconds", "Time spent handing a message to ASGI, not client latency.",
    buckets=(.005, .01, .025, .05, .1, .25, .5, 1, 2.5, 5), registry=REGISTRY,
)
for _result in ("sent", "send_error", "outbox_full", "publish_full", "routing_error"):
    WS_MESSAGES.labels(_result)

METHODS = {"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"}


async def observe_http(request: Request, call_next):
    started = perf_counter()
    status = 500
    try:
        response = await call_next(request)
        status = response.status_code
        return response
    finally:
        if request.url.path != "/metrics":
            route = getattr(request.scope.get("route"), "path", None) or "unmatched"
            method = request.method if request.method in METHODS else "OTHER"
            HTTP_REQUESTS.labels(method, route, str(status)).inc()
            HTTP_LATENCY.labels(method, route).observe(perf_counter() - started)


def can_scrape(request: Request) -> bool:
    # Docker DNS resolves the scraper on the private network. Never trust HTTP headers
    # to identify the peer and deny access if the scraper is absent.
    host = environ.get("DORMEOW_METRICS_PEER")
    if not host or request.client is None:
        return False
    try:
        return request.client.host in {entry[4][0] for entry in getaddrinfo(host, None)}
    except OSError:
        return False
