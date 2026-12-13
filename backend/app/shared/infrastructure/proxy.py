from asyncio import get_running_loop

from starlette.datastructures import Headers
from starlette.types import ASGIApp, Receive, Scope, Send


class TrustedProxyScheme:
    """Honor TLS termination only on the configured HTTPS host from the Compose frontend."""

    def __init__(self, app: ASGIApp, *, peer: str, origin: str) -> None:
        self.app = app
        self.peer = peer
        self.host = origin.removeprefix("https://") if origin.startswith("https://") else ""

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        client = scope.get("client")
        if self.peer and self.host and client and scope["type"] in ("http", "websocket"):
            headers = Headers(scope=scope)
            if (
                headers.getlist("host") == [self.host]
                and headers.getlist("x-forwarded-proto") == ["https"]
                and await self.is_peer(client[0])
            ):
                scope = {**scope, "scheme": "https" if scope["type"] == "http" else "wss"}
        await self.app(scope, receive, send)

    async def is_peer(self, address: str) -> bool:
        try:
            peers = await get_running_loop().getaddrinfo(self.peer, None)
        except OSError:
            return False
        return any(peer[4][0] == address for peer in peers)
