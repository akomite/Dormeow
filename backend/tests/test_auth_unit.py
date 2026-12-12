import string
from datetime import UTC, datetime
from secrets import token_urlsafe
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from backend.app.auth.csrf import CSRF_COOKIE, SESSION_COOKIE, AuthSettings
from backend.app.auth.domain import (
    Account,
    AuthError,
    SessionState,
    normalize_login,
    validate_password,
)
from backend.app.auth.infrastructure import (
    Argon2Passwords,
    SessionTokens,
    get_auth_service,
)
from backend.app.auth.rate_limit import Limit, RateLimited, RateLimiter
from backend.app.main import app

ORIGIN = "http://127.0.0.1:8000"


@pytest.mark.parametrize("login", ["a", "_-A09", "A" * 127])
def test_login_boundaries(login: str) -> None:
    assert normalize_login(login) == login.lower()


@pytest.mark.parametrize(
    "login", ["", "a" * 128, "a b", "я", "é", "a\n", " a", "a.", "☃"]
)
def test_invalid_login(login: str) -> None:
    with pytest.raises(AuthError, match="VALIDATION_ERROR"):
        normalize_login(login)


def test_password_accepts_every_allowed_character() -> None:
    alphabet = string.ascii_letters + string.digits + string.punctuation
    alphabet += "АБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯабвгдеёжзийклмнопрстуфхцчшщъыьэюя"
    for char in alphabet:
        validate_password(char * 6, char * 6)
    validate_password("Z" * 30, "Z" * 30)


@pytest.mark.parametrize(
    "password",
    ["a" * 5, "a" * 31, "space ", "tab\tA1", "abc🦊12", "abcdef\n", "é12345"],
)
def test_invalid_password(password: str) -> None:
    with pytest.raises(AuthError, match="VALIDATION_ERROR"):
        validate_password(password, password)


def test_confirmation_must_match_without_trimming_or_normalization() -> None:
    with pytest.raises(AuthError) as failure:
        validate_password("ЁAb1!?a", "ёAb1!?a")
    assert failure.value.field_name == "password_confirmation"


def test_argon2_uses_unique_salts_and_session_tokens_are_hashed() -> None:
    passwords = Argon2Passwords()
    password = token_urlsafe(14)
    first = passwords.hash(password)
    second = passwords.hash(password)
    assert first.startswith("$argon2id$") and second.startswith("$argon2id$")
    assert first != second
    assert passwords.verify(first, password)
    assert not passwords.verify(first, password + "a")
    assert not passwords.verify(None, password)

    tokens = SessionTokens()
    token = tokens.issue()
    assert tokens.digest(token) not in (None, token)
    assert tokens.digest("bad token") is None


def test_csrf_is_bound_to_guest_and_rotates_on_login() -> None:
    config = AuthSettings(ORIGIN, b"test-only-key")
    guest_token, guest = config.csrf_token(None, None)
    config.verify_csrf([guest_token], None, guest)
    with pytest.raises(AuthError, match="CSRF_INVALID"):
        config.verify_csrf([guest_token], None, SessionTokens().issue())

    session = SessionTokens().issue()
    session_token, new_guest = config.csrf_token(session, guest)
    assert new_guest is None
    config.verify_csrf([session_token], session, guest)
    for value in (guest_token, "токен", ""):
        with pytest.raises(AuthError, match="CSRF_INVALID"):
            config.verify_csrf([value], session, guest)


def test_login_limits_only_failed_attempts_and_expire() -> None:
    now = [100.0]
    rate = RateLimiter(lambda: now[0])
    for _ in range(10):
        with rate.login_attempt("member", "first-ip", 30):
            pass
    for _ in range(5):
        with pytest.raises(AuthError, match="INVALID_CREDENTIALS"):
            with rate.login_attempt("member", "first-ip", 30):
                raise AuthError("INVALID_CREDENTIALS")
    with pytest.raises(RateLimited) as failure:
        with rate.login_attempt("member", "second-ip", 30):
            pytest.fail("must be blocked even from a different IP")
    assert failure.value.retry_after == 900

    for name in ("first", "second"):
        with pytest.raises(AuthError, match="INVALID_CREDENTIALS"):
            with rate.login_attempt(name, "other-ip", 2):
                raise AuthError("INVALID_CREDENTIALS")
    with pytest.raises(RateLimited):
        with rate.login_attempt("new-login", "other-ip", 2):
            pytest.fail("must be blocked even with a different login")

    now[0] += 900
    with rate.login_attempt("member", "first-ip", 30):
        pass


def test_multi_key_limit_rejection_does_not_charge_the_other_bucket() -> None:
    limiter = RateLimiter(lambda: 0)
    shared = Limit("test", "shared", 1, 60)
    separate = Limit("test", "separate", 1, 60)
    limiter.consume(shared)
    with pytest.raises(RateLimited):
        limiter.consume(separate, shared)
    limiter.consume(separate)


def test_openapi_exposes_auth_contract_without_moderation_routes() -> None:
    allowed = {
        "csrf": ("get", "csrf", "200"),
        "register": ("post", "register", "201"),
        "login": ("post", "login", "200"),
        "logout": ("post", "logout", "204"),
        "me": ("get", "me", "200"),
        "change-password": ("post", "changePassword", "204"),
    }
    schema = app.openapi()
    paths = {
        path: operations
        for path, operations in schema["paths"].items()
        if path.startswith("/api/v1/auth/")
    }
    assert set(paths) == {f"/api/v1/auth/{suffix}" for suffix in allowed}
    for suffix, (method, operation_id, success_code) in allowed.items():
        operation = paths[f"/api/v1/auth/{suffix}"][method]
        assert operation["operationId"] == operation_id
        assert success_code in operation["responses"]
        if method == "post":
            assert any(
                parameter["name"] == "X-CSRF-Token" and parameter["required"]
                for parameter in operation["parameters"]
            )
        if suffix in {"me", "logout", "change-password"}:
            assert operation["security"] == [{"sessionCookie": []}]
    assert (
        schema["components"]["securitySchemes"]["sessionCookie"]["name"]
        == SESSION_COOKIE
    )


@pytest.fixture
def auth_stub(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("AUTH_DB_PASSWORD", raising=False)
    monkeypatch.delenv("AUTH_CSRF_SECRET", raising=False)
    monkeypatch.setenv("AUTH_ALLOWED_ORIGIN", ORIGIN)
    service = Mock()
    monkeypatch.setitem(app.dependency_overrides, get_auth_service, lambda: service)
    return service


def test_guest_registration_limit_and_no_session(auth_stub) -> None:
    account = Account(uuid4(), "demo", "PENDING")
    auth_stub.register.return_value = account
    password = token_urlsafe(12)
    with TestClient(app, base_url=ORIGIN) as client:
        csrf = client.get("/api/v1/auth/csrf")
        assert csrf.headers["cache-control"] == "no-store"
        assert "HttpOnly" in csrf.headers["set-cookie"]
        assert CSRF_COOKIE in client.cookies
        headers = {"Origin": ORIGIN, "X-CSRF-Token": csrf.json()["csrf_token"]}
        body = {
            "login": "demo",
            "password": password,
            "password_confirmation": password,
        }
        for _ in range(5):
            created = client.post("/api/v1/auth/register", json=body, headers=headers)
            assert created.status_code == 201
            assert created.json() == {
                "id": str(account.id),
                "login": "demo",
                "status": "PENDING",
            }
            assert SESSION_COOKIE not in client.cookies
        blocked = client.post("/api/v1/auth/register", json=body, headers=headers)
    assert blocked.status_code == 429
    assert int(blocked.headers["retry-after"]) > 0
    assert blocked.json()["error"]["code"] == "RATE_LIMITED"
    assert auth_stub.register.call_count == 5


def test_validation_csrf_and_origin_errors_never_echo_credentials(
    auth_stub, caplog
) -> None:
    secret = token_urlsafe(14)
    with TestClient(app, base_url=ORIGIN) as client:
        csrf = client.get("/api/v1/auth/csrf").json()["csrf_token"]
        body = {"login": "synthetic", "password": secret}
        for headers in (
            {},
            {"Origin": ORIGIN},
            {"X-CSRF-Token": csrf},
            {"Origin": "https://untrusted.test", "X-CSRF-Token": csrf},
        ):
            denied = client.post("/api/v1/auth/login", json=body, headers=headers)
            assert denied.status_code == 403
            assert denied.json()["error"]["code"] == "CSRF_INVALID"
        headers = {"Origin": ORIGIN, "X-CSRF-Token": csrf}
        invalid = client.post(
            "/api/v1/auth/login", json={**body, secret: secret}, headers=headers
        )
        assert invalid.status_code == 422 and secret not in invalid.text
        assert UUID(invalid.json()["error"]["request_id"])
        assert invalid.json()["error"]["details"]["fields"]

        auth_stub.login.side_effect = RuntimeError(f"{secret} {csrf}")
        error = client.post("/api/v1/auth/login", json=body, headers=headers)
        assert error.status_code == 500
        assert error.json()["error"]["code"] == "INTERNAL_ERROR"
        assert error.json()["error"]["request_id"] in caplog.text
        assert secret not in caplog.text and csrf not in caplog.text


def test_https_cookie_flags_and_per_account_rate_limit(
    auth_stub, monkeypatch: pytest.MonkeyPatch
) -> None:
    origin = "https://dormeow.test"
    monkeypatch.setenv("AUTH_ALLOWED_ORIGIN", origin)
    monkeypatch.setenv("AUTH_CSRF_SECRET", token_urlsafe(32))
    token = SessionTokens().issue()
    state = SessionState(
        Account(uuid4(), "demo", "PENDING"), datetime.now(UTC), None, "demo-hash"
    )
    auth_stub.login.return_value = (state, token)
    auth_stub.session.return_value = state

    with (
        TestClient(app, base_url=origin) as browser,
        TestClient(app, base_url=origin) as other,
    ):
        csrf = browser.get("/api/v1/auth/csrf")
        assert "Secure" in csrf.headers["set-cookie"]
        response = browser.post(
            "/api/v1/auth/login",
            json={"login": "demo", "password": "secret"},
            headers={"Origin": origin, "X-CSRF-Token": csrf.json()["csrf_token"]},
        )
        session_cookie = next(
            c
            for c in response.headers.get_list("set-cookie")
            if c.startswith(SESSION_COOKIE)
        )
        for attribute in (
            "HttpOnly",
            "Secure",
            "SameSite=lax",
            "Path=/",
            "Max-Age=2592000",
        ):
            assert attribute in session_cookie
        assert "Domain=" not in session_cookie and token not in response.text
        assert response.json()["session_expires_at"].endswith("+03:00")

        for _ in range(120):
            assert browser.get("/api/v1/auth/me").status_code == 200
        other.cookies.set(SESSION_COOKIE, SessionTokens().issue())
        assert other.get("/api/v1/auth/me").status_code == 429
