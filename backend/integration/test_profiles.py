from hashlib import sha256
from secrets import token_urlsafe
from uuid import uuid4

from backend.integration import test_compose
from backend.integration.test_auth import browser, csrf_headers, error_code

Stack = test_compose.Stack
stack = test_compose.stack
PROFILE = "/api/v1/profiles/me"
USERS = "/api/v1/users"
AVATARS = "/api/v1/avatars"
ME = "/api/v1/auth/me"


def identity(stack: Stack, *, active: bool = True):
    user_id = uuid4()
    token = token_urlsafe(32)
    token_hash = sha256(token.encode()).hexdigest()
    account_status, approved_at = ("ACTIVE", "now()") if active else ("PENDING", "NULL")
    stack.sql(
        "dormeow_auth",
        f"""
        INSERT INTO users (id, login, password_hash, status, approved_at)
        VALUES ('{user_id}', 'fixture-{user_id.hex}', 'unused-fixture', '{account_status}', {approved_at});
        INSERT INTO sessions (user_id, token_hash, created_at, expires_at)
        VALUES ('{user_id}', '{token_hash}', now(), now() + interval '720 hours');
    """,
    )
    client = browser(stack)
    client.cookies.set("dormeow_session", token)
    return user_id, client


def data(**overrides):
    return {
        "display_name": "Test Name",
        "phone": "8 (000) 000-00-00",
        "bank_name": "Test Bank",
        **overrides,
    }


def put(client, payload):
    return client.put(PROFILE, json=payload, headers=csrf_headers(client))


def test_profile_lifecycle_updates_me_and_invalid_put_is_atomic(stack: Stack) -> None:
    user_id, client = identity(stack)
    with client:
        assert client.get(ME).json()["profile_completed"] is False
        result = put(client, data(building="2А", apartment="0512"))
        assert result.status_code == 200
        saved = result.json()
        assert saved == {
            "id": str(user_id),
            "login": f"fixture-{user_id.hex}",
            "display_name": "Test Name",
            "phone": "+70000000000",
            "bank_name": "Test Bank",
            "avatar_key": "cat_01",
            "building": "2А",
            "apartment": "0512",
        }
        me = client.get(ME).json()
        assert me["profile_completed"] is True and me["profile"] == saved

        changed = put(client, data(avatar_key="cat_02", apartment="0512")).json()
        assert changed["building"] is None and changed["apartment"] == "0512"
        assert changed["avatar_key"] == "cat_02"
        changed = put(client, data(building="2А", apartment=None)).json()
        assert changed["avatar_key"] == "cat_02"
        assert changed["building"] == "2А" and changed["apartment"] is None
        saved = put(client, data()).json()
        assert saved["building"] is None and saved["apartment"] is None

        for field in ("display_name", "phone", "bank_name"):
            payload = data()
            del payload[field]
            response = put(client, payload)
            assert error_code(response, 422) == "VALIDATION_ERROR"
            assert response.json()["error"]["details"]["fields"][0]["path"] == field
        for payload in (
            data(display_name=" \t"),
            data(bank_name="\u00a0"),
            data(phone=" "),
            data(avatar_key="unknown"),
            data(avatar_key=None),
            data(building="x" * 21),
            data(apartment=512),
            data(display_name="x" * 51),
            data(bank_name="x" * 101),
            data(display_name="A\0B"),
        ):
            assert error_code(put(client, payload), 422) == "VALIDATION_ERROR"
            assert client.get(ME).json()["profile"] == saved


def test_access_avatar_assets_and_directory_for_arbitrary_uuids(stack: Stack) -> None:
    pending_id, pending = identity(stack, active=False)
    incomplete_id, incomplete = identity(stack)
    owner_id, owner = identity(stack)
    with pending, incomplete, owner, browser(stack) as guest:
        for client, status, code in (
            (guest, 401, "AUTH_REQUIRED"),
            (pending, 403, "ACCOUNT_PENDING"),
        ):
            for path in (AVATARS, USERS, f"{USERS}/{owner_id}"):
                assert error_code(client.get(path), status) == code
            assert error_code(put(client, data()), status) == code

        assert error_code(incomplete.get(USERS), 403) == "PROFILE_REQUIRED"
        assert (
            error_code(incomplete.get(f"{USERS}/{owner_id}"), 403) == "PROFILE_REQUIRED"
        )
        avatars = incomplete.get(AVATARS)
        assert avatars.status_code == 200
        assert {entry["key"] for entry in avatars.json()} == {"cat_01", "cat_02"}
        for entry in avatars.json():
            asset = guest.get(entry["url"])
            assert asset.status_code == 200 and asset.headers[
                "content-type"
            ].startswith("image/svg+xml")
            assert "<svg" in asset.text

        headers = csrf_headers(owner)
        for wrong in ({}, {**headers, "Origin": "https://untrusted.test"}):
            assert (
                error_code(owner.put(PROFILE, json=data(), headers=wrong), 403)
                == "CSRF_INVALID"
            )
        assert owner.get(ME).json()["profile"] is None
        assert put(owner, data()).status_code == 200

        # Exercise the visibility predicate even with a legacy profile on a pending account.
        stack.sql(
            "dormeow_auth",
            f"""
            INSERT INTO profiles (user_id, display_name, phone, bank_name, avatar_key)
            VALUES ('{pending_id}', 'Hidden test', '+70000000000', 'Test Bank', 'cat_01')
        """,
        )
        expected = {}
        for index in range(6):
            user_id, member = identity(stack)
            with member:
                result = put(member, data(display_name=f"Test member {index}"))
                assert result.status_code == 200
                expected[str(user_id)] = result.json()

        response = owner.get(USERS)
        assert (
            response.status_code == 200
            and response.headers["cache-control"] == "no-store"
        )
        entries = {entry["id"]: entry for entry in response.json()}
        for user_id, profile in expected.items():
            assert entries[user_id] == {
                key: profile[key] for key in ("id", "display_name", "avatar_key")
            }
            detail = owner.get(f"{USERS}/{user_id}")
            assert detail.status_code == 200 and detail.json() == profile
        assert all(
            set(entry) == {"id", "display_name", "avatar_key"}
            for entry in entries.values()
        )
        for hidden in (pending_id, incomplete_id, uuid4()):
            assert str(hidden) not in entries
            assert (
                error_code(owner.get(f"{USERS}/{hidden}"), 404) == "RESOURCE_NOT_FOUND"
            )

        target_id, target = next(iter(expected.items()))
        assert (
            error_code(put(owner, data(user_id=target_id)), 422) == "VALIDATION_ERROR"
        )
        assert (
            owner.put(
                f"{USERS}/{target_id}", json=data(), headers=csrf_headers(owner)
            ).status_code
            == 405
        )
        assert owner.get(f"{USERS}/{target_id}").json() == target
