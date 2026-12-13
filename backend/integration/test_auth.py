import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from hashlib import sha256
from secrets import token_urlsafe
from threading import Barrier
from uuid import UUID, uuid4

import httpx
import pytest

from backend.integration import test_compose

Stack = test_compose.Stack
stack = test_compose.stack

ORIGIN = "http://127.0.0.1:8000"
AUTH = "/api/v1/auth"
SESSION_COOKIE = "dormeow_session"
CLI_DRIVER = """
import json, sys
from unittest.mock import patch
from backend.app.auth import cli

args, answers = json.load(sys.stdin)
with patch.object(cli, 'getpass', side_effect=answers):
    raise SystemExit(cli.main(args))
"""


@dataclass(frozen=True)
class Administrator:
    login: str
    password: str = field(repr=False)


def run_cli(
    stack: Stack, *arguments: str, passwords: list[str], exit_code: int = 0
) -> str:
    return stack.compose(
        "exec",
        "-T",
        "backend",
        "python",
        "-c",
        CLI_DRIVER,
        input_text=json.dumps([arguments, passwords]),
        expected_exit=exit_code,
    )


@pytest.fixture(scope="module")
def administrator(stack: Stack) -> Administrator:
    login, password = f"admin-{uuid4().hex}", token_urlsafe(15)
    assert "created" in run_cli(
        stack, "bootstrap-admin", login, passwords=[password, password]
    )
    assert "ADMIN_ALREADY_CONFIGURED" in run_cli(
        stack,
        "bootstrap-admin",
        f"admin-{uuid4().hex}",
        passwords=[password, password],
        exit_code=1,
    )
    return Administrator(login, password)


def browser(stack: Stack) -> httpx.Client:
    return httpx.Client(
        base_url=f"http://{stack.compose('port', 'frontend', '8080')}", timeout=10
    )


def csrf_headers(client: httpx.Client) -> dict[str, str]:
    response = client.get(f"{AUTH}/csrf")
    assert response.status_code == 200
    return {"Origin": ORIGIN, "X-CSRF-Token": response.json()["csrf_token"]}


def credentials(login: str, password: str) -> dict[str, str]:
    return {"login": login, "password": password}


def register(client: httpx.Client, login: str, password: str) -> httpx.Response:
    return client.post(
        f"{AUTH}/register",
        headers=csrf_headers(client),
        json={**credentials(login, password), "password_confirmation": password},
    )


def login(client: httpx.Client, name: str, password: str) -> httpx.Response:
    return client.post(
        f"{AUTH}/login", headers=csrf_headers(client), json=credentials(name, password)
    )


def error_code(response: httpx.Response, status: int) -> str:
    assert response.status_code == status
    error = response.json()["error"]
    assert set(error) == {"code", "message", "details", "request_id"}
    assert UUID(error["request_id"])
    return error["code"]


def test_csrf_reuse_is_limited_to_the_current_session(stack: Stack) -> None:
    name, password = f"csrf-{uuid4().hex}", token_urlsafe(15)
    stack.compose(
        "exec", "-T", "backend", "python", "-c",
        "import json, sys; from backend.app.auth.infrastructure import get_auth_service; "
        "name, password = json.load(sys.stdin); get_auth_service().register(name, password, password)",
        input_text=json.dumps([name, password]),
    )
    with browser(stack) as client:
        guest = csrf_headers(client)
        body = credentials(name, password)
        assert client.post(f"{AUTH}/login", headers=guest, json=body).status_code == 200
        first = csrf_headers(client)
        assert csrf_headers(client) == first
        assert error_code(client.post(f"{AUTH}/logout", headers=guest), 403) == "CSRF_INVALID"
        assert client.post(f"{AUTH}/login", headers=first, json=body).status_code == 200
        assert error_code(client.post(f"{AUTH}/logout", headers=first), 403) == "CSRF_INVALID"
        assert client.get(f"{AUTH}/me").status_code == 200
        second = csrf_headers(client)
        assert second != first
        assert client.post(f"{AUTH}/logout", headers=second).status_code == 204
        assert error_code(client.post(f"{AUTH}/login", headers=second, json=body), 403) == "CSRF_INVALID"


def test_concurrent_case_insensitive_registration(stack: Stack) -> None:
    name, password = f"race-{uuid4().hex}", token_urlsafe(15)
    ready = Barrier(2)

    def attempt(login_name: str) -> httpx.Response:
        with browser(stack) as client:
            headers = csrf_headers(client)
            ready.wait(timeout=10)
            response = client.post(
                f"{AUTH}/register",
                headers=headers,
                json={
                    **credentials(login_name, password),
                    "password_confirmation": password,
                },
            )
            assert SESSION_COOKIE not in client.cookies
            return response

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = sorted(
            pool.map(attempt, (name, name.upper())),
            key=lambda result: result.status_code,
        )

    created, conflict = results
    assert created.status_code == 201
    assert created.json() == {
        "id": str(UUID(created.json()["id"])),
        "login": name,
        "status": "PENDING",
    }
    assert error_code(conflict, 409) == "LOGIN_TAKEN"
    assert (
        stack.sql(
            "dormeow_auth",
            f"""
        SELECT count(*), bool_and(password_hash LIKE '$argon2id$%'),
               (SELECT count(*) FROM sessions WHERE user_id IN (SELECT id FROM users WHERE login = '{name}'))
        FROM users WHERE login = '{name}'
    """,
        )
        == "1|t|0"
    )


def test_session_lifecycle_and_admin_reset(
    stack: Stack, administrator: Administrator
) -> None:
    admin_login, admin_password = administrator.login, administrator.password
    name = f"session-{uuid4().hex}"
    old_password, new_password, replacement, wrong_password = (
        token_urlsafe(15) for _ in range(4)
    )
    with browser(stack) as first, browser(stack) as second:
        assert error_code(first.get(f"{AUTH}/me"), 401) == "AUTH_REQUIRED"
        account = register(first, name, old_password)
        assert account.status_code == 201 and SESSION_COOKIE not in first.cookies
        user_id = str(UUID(account.json()["id"]))

        assert (
            error_code(login(first, name, wrong_password), 401) == "INVALID_CREDENTIALS"
        )
        missing = login(first, f"missing-{uuid4().hex}", wrong_password)
        assert error_code(missing, 401) == "INVALID_CREDENTIALS"
        before = csrf_headers(first)
        pending = first.post(
            f"{AUTH}/login",
            headers=before,
            json=credentials(name.upper(), old_password),
        )
        assert pending.status_code == 200 and pending.json()["status"] == "PENDING"
        first_token = first.cookies[SESSION_COOKIE]
        assert first_token not in pending.text
        assert (
            error_code(first.post(f"{AUTH}/logout", headers=before), 403)
            == "CSRF_INVALID"
        )

        assert login(second, name, old_password).status_code == 200
        second_token = second.cookies[SESSION_COOKIE]
        assert first_token != second_token
        assert (
            stack.sql(
                "dormeow_auth",
                f"""
            SELECT count(*), bool_and(expires_at - created_at = interval '720 hours'),
                count(*) FILTER (WHERE token_hash IN ('{sha256(first_token.encode()).hexdigest()}',
                                                       '{sha256(second_token.encode()).hexdigest()}'))
            FROM sessions WHERE user_id = '{user_id}'
        """,
            )
            == "2|t|2"
        )

        assert f"{user_id}\t{name}" in run_cli(
            stack, "list-pending", "--admin", admin_login, passwords=[admin_password]
        )
        assert "ACCESS_DENIED" in run_cli(
            stack,
            "approve",
            "--admin",
            name,
            user_id,
            passwords=[old_password],
            exit_code=1,
        )
        assert "approved" in run_cli(
            stack,
            "approve",
            "--admin",
            admin_login,
            user_id,
            passwords=[admin_password],
        )
        assert "NOT_PENDING" in run_cli(
            stack,
            "reject",
            "--admin",
            admin_login,
            user_id,
            passwords=[admin_password],
            exit_code=1,
        )
        active = first.get(f"{AUTH}/me")
        assert active.status_code == 200
        assert active.json()["status"] == "ACTIVE" and active.json()["profile"] is None
        logged_out = first.post(f"{AUTH}/logout", headers=csrf_headers(first))
        assert (
            logged_out.status_code == 204
            and not logged_out.content
            and SESSION_COOKIE not in first.cookies
        )
        assert error_code(first.get(f"{AUTH}/me"), 401) == "AUTH_REQUIRED"
        assert second.get(f"{AUTH}/me").status_code == 200
        assert login(first, name, old_password).json()["status"] == "ACTIVE"

        body = {
            "old_password": wrong_password,
            "new_password": new_password,
            "password_confirmation": new_password,
        }
        wrong = second.post(
            f"{AUTH}/change-password", headers=csrf_headers(second), json=body
        )
        assert error_code(wrong, 401) == "INVALID_CREDENTIALS"
        assert second.get(f"{AUTH}/me").status_code == 200
        changed = second.post(
            f"{AUTH}/change-password",
            headers=csrf_headers(second),
            json={**body, "old_password": old_password},
        )
        assert changed.status_code == 204 and SESSION_COOKIE not in second.cookies
        for client in (first, second):
            assert error_code(client.get(f"{AUTH}/me"), 401) == "AUTH_REQUIRED"
        assert (
            error_code(login(second, name, old_password), 401) == "INVALID_CREDENTIALS"
        )
        assert login(first, name, new_password).status_code == 200
        assert login(second, name, new_password).status_code == 200

        assert "--identity-verified" in run_cli(
            stack,
            "reset-password",
            "--admin",
            admin_login,
            user_id,
            passwords=[],
            exit_code=2,
        )
        assert "reset" in run_cli(
            stack,
            "reset-password",
            "--admin",
            admin_login,
            user_id,
            "--identity-verified",
            passwords=[admin_password, replacement, replacement],
        )
        for client in (first, second):
            assert error_code(client.get(f"{AUTH}/me"), 401) == "AUTH_REQUIRED"
        assert (
            error_code(login(second, name, new_password), 401) == "INVALID_CREDENTIALS"
        )
        assert login(second, name, replacement).status_code == 200
        stack.sql(
            "dormeow_auth",
            f"""
            UPDATE sessions SET created_at = now() - interval '720 hours', expires_at = now()
            WHERE user_id = '{user_id}' AND revoked_at IS NULL
        """,
        )
        assert error_code(second.get(f"{AUTH}/me"), 401) == "AUTH_REQUIRED"

        logs = stack.compose("logs", "--no-color", "backend")
        for secret in (
            old_password,
            new_password,
            replacement,
            wrong_password,
            admin_password,
            first_token,
            second_token,
            before["X-CSRF-Token"],
        ):
            assert secret not in logs


def test_cli_rejection_removes_account_and_sessions(
    stack: Stack, administrator: Administrator
) -> None:
    admin_login, admin_password = administrator.login, administrator.password
    name, password = f"reject-{uuid4().hex}", token_urlsafe(15)
    with browser(stack) as client:
        created = register(client, name, password)
        assert created.status_code == 201
        user_id = str(UUID(created.json()["id"]))
        assert login(client, name, password).status_code == 200
        assert "rejected" in run_cli(
            stack, "reject", "--admin", admin_login, user_id, passwords=[admin_password]
        )
        assert error_code(client.get(f"{AUTH}/me"), 401) == "AUTH_REQUIRED"
        assert (
            stack.sql(
                "dormeow_auth",
                f"SELECT (SELECT count(*) FROM users WHERE id='{user_id}'), "
                f"(SELECT count(*) FROM sessions WHERE user_id='{user_id}')",
            )
            == "0|0"
        )
        assert register(client, name, password).status_code == 201


def test_login_rate_limit_counts_case_insensitive_failures(stack: Stack) -> None:
    name, password = f"throttle-{uuid4().hex}", token_urlsafe(15)
    with browser(stack) as client:
        for attempt in range(5):
            response = login(client, name if attempt % 2 else name.upper(), password)
            assert error_code(response, 401) == "INVALID_CREDENTIALS"
        denied = login(client, name.upper(), password)
        assert error_code(denied, 429) == "RATE_LIMITED"
        assert 1 <= int(denied.headers["retry-after"]) <= 900


def test_cleanup_keeps_sessions_for_30_days_after_effective_end(
    stack: Stack, administrator: Administrator
) -> None:
    ids = [str(uuid4()) for _ in range(6)]
    rows = []
    for session_id, (expires, revoked) in zip(
        ids,
        ((-31, None), (-10, -31), (-31, -15), (-29, None), (-15, -29), (29, None)),
        strict=True,
    ):
        token_hash = sha256(uuid4().bytes).hexdigest()
        revoked_at = (
            "NULL" if revoked is None else f"now() + interval '{revoked * 24} hours'"
        )
        rows.append(
            f"('{session_id}', '{token_hash}', now() + interval '{(expires - 30) * 24} hours', "
            f"now() + interval '{expires * 24} hours', {revoked_at})",
        )
    values = ", ".join(rows)
    stack.sql(
        "dormeow_auth",
        f"""
        INSERT INTO sessions (id, user_id, token_hash, created_at, expires_at, revoked_at)
        SELECT fixture.id::uuid, users.id, fixture.token_hash, fixture.created_at,
               fixture.expires_at, fixture.revoked_at
        FROM (VALUES {values}) AS fixture(id, token_hash, created_at, expires_at, revoked_at)
        CROSS JOIN users WHERE users.login = '{administrator.login}'
    """,
    )
    stack.compose(
        "exec",
        "-T",
        "backend",
        "python",
        "-c",
        "from backend.app.auth.infrastructure import get_auth_service; get_auth_service().cleanup_sessions()",
    )
    id_list = ", ".join(f"'{session_id}'" for session_id in ids)
    assert set(
        stack.sql(
            "dormeow_auth", f"SELECT id FROM sessions WHERE id IN ({id_list})"
        ).splitlines()
    ) == set(ids[3:])
