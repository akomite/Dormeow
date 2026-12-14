import pytest
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import PlainTextResponse
from starlette.routing import Route
from starlette.testclient import TestClient

from backend.app.shared.infrastructure.proxy import TrustedProxyScheme


@pytest.mark.parametrize(
    ("peer", "address", "host", "forwarded_scheme", "scheme"),
    [
        ("127.0.0.1", "127.0.0.1", "dormeow.test", "https", "https"),
        ("127.0.0.1", "192.0.2.1", "dormeow.test", "https", "http"),
        ("127.0.0.1", "127.0.0.1", "foreign.test", "https", "http"),
        ("127.0.0.1", "127.0.0.1", "dormeow.test", "https,http", "http"),
        ("", "127.0.0.1", "dormeow.test", "https", "http"),
    ],
)
def test_only_the_configured_proxy_and_host_can_forward_https(peer, address, host, forwarded_scheme, scheme):
    async def request_info(request: Request):
        return PlainTextResponse(f"{request.url.scheme} {request.client.host}")

    app = Starlette(routes=[Route("/", request_info)])
    proxy = TrustedProxyScheme(app, peer=peer, origin="https://dormeow.test")
    with TestClient(proxy, client=(address, 1234)) as client:
        response = client.get("/", headers={
            "Host": host,
            "X-Forwarded-Proto": forwarded_scheme,
            "X-Forwarded-For": "192.0.2.99",
        })
    assert response.text == f"{scheme} {address}"
