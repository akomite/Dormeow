from base64 import b64decode, urlsafe_b64encode
from hmac import compare_digest, digest
from json import dumps, loads
from uuid import UUID

from backend.app.shared.api_error import ApiError


class Cursors:
    def __init__(self, secret: bytes) -> None:
        self.secret = secret

    def encode(
        self, actor: UUID, pair: UUID | None, position: str, version: int | None
    ) -> str:
        data = dumps(
            [str(actor), str(pair) if pair else None, position, version],
            separators=(",", ":"),
        ).encode()
        return urlsafe_b64encode(self._sign(data) + data).decode("ascii")

    def decode(
        self, token: str, actor: UUID, pair: UUID | None
    ) -> tuple[str, int | None]:
        try:
            if len(token) > 512:
                raise ValueError
            raw = b64decode(token, altchars=b"-_", validate=True)
            signature, data = raw[:32], raw[32:]
            if not compare_digest(signature, self._sign(data)):
                raise ValueError
            owner, target, position, version = loads(data)
            if owner != str(actor) or target != (str(pair) if pair else None):
                raise ValueError
        except (ValueError, TypeError):
            raise ApiError("VALIDATION_ERROR", field_name="cursor") from None
        return position, version

    def _sign(self, data: bytes) -> bytes:
        return digest(self.secret, b"dormeow:finance-cursor:" + data, "sha256")
