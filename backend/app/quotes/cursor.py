from base64 import b64decode, urlsafe_b64encode
from datetime import datetime
from hmac import compare_digest, digest
from json import dumps, loads
from uuid import UUID

from backend.app.quotes.domain import Quote
from backend.app.shared.api_error import ApiError


class QuoteCursor:
    def __init__(self, key: bytes, actor: UUID, author: UUID | None) -> None:
        self.key = key
        self.scope = [str(actor), str(author) if author else None]

    def encode(self, quote: Quote) -> str:
        body = dumps(
            [self.scope, quote.created_at.isoformat(), str(quote.sequence_no)],
            separators=(",", ":"),
        ).encode()
        return urlsafe_b64encode(self._sign(body) + body).decode("ascii")

    def decode(self, token: str) -> tuple[datetime, int]:
        try:
            if len(token) > 512:
                raise ValueError
            data = b64decode(token, altchars=b"-_", validate=True)
            signature, body = data[:32], data[32:]
            if not compare_digest(signature, self._sign(body)):
                raise ValueError
            scope, created, sequence = loads(body)
            timestamp = datetime.fromisoformat(created)
            sequence_no = int(sequence)
            if (
                scope != self.scope
                or timestamp.utcoffset() is None
                or not 0 < sequence_no < 2**63
            ):
                raise ValueError
            return timestamp, sequence_no
        except (ValueError, TypeError, OverflowError):
            raise ApiError("VALIDATION_ERROR", field_name="cursor") from None

    def _sign(self, body: bytes) -> bytes:
        return digest(self.key, b"dormeow:quotes-cursor:" + body, "sha256")
