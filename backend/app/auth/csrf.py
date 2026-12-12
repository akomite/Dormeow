from dataclasses import dataclass, field
from hmac import compare_digest, digest
from os import environ
from secrets import token_bytes, token_urlsafe
from urllib.parse import urlsplit

from backend.app.auth.domain import AuthError
from backend.app.auth.infrastructure import TOKEN_PATTERN

SESSION_COOKIE = "dormeow_session"
CSRF_COOKIE = "dormeow_csrf"


@dataclass(frozen=True)
class AuthSettings:
    origin: str
    csrf_key: bytes = field(repr=False)
    login_ip_limit: int = 30

    @property
    def secure_cookies(self) -> bool:
        return self.origin.startswith("https://")

    @classmethod
    def from_environment(cls) -> "AuthSettings":
        origin = environ.get("AUTH_ALLOWED_ORIGIN", "http://127.0.0.1:8000")
        parts = urlsplit(origin)
        if (
            parts.scheme not in ("http", "https")
            or not parts.hostname
            or parts.username is not None
            or origin != f"{parts.scheme}://{parts.netloc}"
            or (
                parts.scheme == "http"
                and parts.hostname not in {"localhost", "127.0.0.1", "::1"}
            )
        ):
            raise ValueError(
                "AUTH_ALLOWED_ORIGIN must be an HTTPS origin or local HTTP origin"
            )
        key = environ.get("AUTH_CSRF_SECRET", "").encode("utf-8")
        if (key or parts.scheme == "https") and len(key) < 32:
            raise ValueError(
                "AUTH_CSRF_SECRET must contain at least 32 bytes for HTTPS or when set"
            )
        ip_limit = int(environ.get("AUTH_LOGIN_IP_LIMIT", "30"))
        if ip_limit < 1:
            raise ValueError("AUTH_LOGIN_IP_LIMIT must be positive")
        return cls(origin, key or token_bytes(32), ip_limit)

    def check_origin(self, origins: list[str], *, required: bool = True) -> None:
        if origins != [self.origin] and (required or origins):
            raise AuthError("CSRF_INVALID")

    def csrf_token(
        self, session: str | None, guest: str | None
    ) -> tuple[str, str | None]:
        binding = csrf_binding(session, guest)
        if binding is not None:
            return digest(self.csrf_key, binding, "sha256").hex(), None
        guest = token_urlsafe(32)
        return digest(
            self.csrf_key, f"guest:{guest}".encode("ascii"), "sha256"
        ).hex(), guest

    def verify_csrf(
        self, headers: list[str], session: str | None, guest: str | None
    ) -> None:
        binding = csrf_binding(session, guest)
        if binding is None or len(headers) != 1:
            raise AuthError("CSRF_INVALID")
        expected = digest(self.csrf_key, binding, "sha256").hex().encode("ascii")
        if not compare_digest(expected, headers[0].encode("utf-8")):
            raise AuthError("CSRF_INVALID")


def csrf_binding(session: str | None, guest: str | None) -> bytes | None:
    if session and TOKEN_PATTERN.fullmatch(session):
        return f"session:{session}".encode("ascii")
    if guest and TOKEN_PATTERN.fullmatch(guest):
        return f"guest:{guest}".encode("ascii")
    return None
