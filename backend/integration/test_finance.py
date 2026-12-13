from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from secrets import token_urlsafe
from threading import Barrier
from uuid import uuid4

from argon2 import PasswordHasher

from backend.integration import test_compose
from backend.integration.test_auth import browser, csrf_headers, error_code, login
from backend.integration.test_profiles import data, put

Stack = test_compose.Stack
stack = test_compose.stack
FIN = "/api/v1/finance"
FIXTURE_PASSWORDS = PasswordHasher(memory_cost=19456, time_cost=2, parallelism=1)


def identity(stack: Stack, *, active: bool = True):
    # Seed accounts only. Login, cookies, CSRF, profile creation and access use the HTTP API.
    user_id, password = uuid4(), token_urlsafe(18)
    username = f"fixture-{user_id.hex}"
    password_hash = FIXTURE_PASSWORDS.hash(password)
    status, approved_at = ("ACTIVE", "now()") if active else ("PENDING", "NULL")
    stack.sql(
        "dormeow_auth",
        f"""
        INSERT INTO users (id, login, password_hash, status, approved_at)
        VALUES ('{user_id}', '{username}', '{password_hash}', '{status}', {approved_at});
    """,
    )
    client = browser(stack)
    assert login(client, username, password).status_code == 200
    return user_id, client


def member(stack: Stack, name: str):
    user_id, client = identity(stack)
    assert put(client, data(display_name=name)).status_code == 200
    return user_id, client


def send(client, path, *, body=None, key=None, headers=None):
    headers = csrf_headers(client) if headers is None else dict(headers)
    headers["Idempotency-Key"] = str(key or uuid4())
    return client.post(FIN + path, json=body, headers=headers)


def debt(client, other, amount=100, direction="OWED_TO_ME", *, key=None, reason=None):
    return send(
        client,
        "/debts",
        body={
            "counterparty_id": str(other),
            "amount": amount,
            "direction": direction,
            "reason": reason,
        },
        key=key,
    )


def settlement(client, pair, version, balance, *, key=None):
    return send(
        client,
        f"/pairs/{pair}/settlements",
        body={"expected_version": version, "expected_balance": balance},
        key=key,
    )


def cancel(client, operation, *, key=None):
    return send(client, f"/operations/{operation}/cancel", key=key)


def get_pair(client, pair):
    result = client.get(f"{FIN}/pairs/{pair}")
    assert result.status_code == 200, result.text
    return result.json()


def history(client, pair, **params):
    return client.get(f"{FIN}/pairs/{pair}/operations", params=params)


def receipt(response, status=201):
    assert response.status_code == status, response.text
    body = response.json()
    assert set(body) == {"operation_id", "pair_id", "version"}
    return body


def test_idempotency_is_scoped_to_actor_and_command_and_preserves_privacy(stack: Stack) -> None:
    aid, a = member(stack, "Key owner")
    bid, b = member(stack, "Key peer")
    _, outsider = member(stack, "Key outsider")
    with closing(a), closing(b), closing(outsider):
        key = uuid4()
        original = receipt(debt(a, bid, 250, key=key))
        pair = original["pair_id"]
        assert error_code(
            settlement(outsider, pair, "1", "250", key=key), 404,
        ) == "RESOURCE_NOT_FOUND"
        assert get_pair(a, pair)["version"] == "1"
        assert receipt(debt(a, bid, 250, key=key)) == original
        assert receipt(debt(b, aid, 50, key=key))["version"] == "2"
        assert get_pair(a, pair)["balance"] == "200"
        paid = receipt(settlement(a, pair, "2", "200", key=key))
        assert receipt(settlement(a, pair, "2", "200", key=key)) == paid
        assert error_code(settlement(a, pair, "2", "199", key=key), 409) == "IDEMPOTENCY_CONFLICT"
        assert get_pair(a, pair)["version"] == "3"


def test_amount_signs_pagination_and_private_history(stack: Stack) -> None:
    aid, a = member(stack, "Alpha")
    bid, b = member(stack, "Beta")
    cid, outsider = member(stack, "Other")
    with closing(a), closing(b), closing(outsider), browser(stack) as guest:
        for amount in (0, 100001, 1.5, 1.0, True, "1"):
            assert error_code(debt(a, bid, amount), 422) == "VALIDATION_ERROR"
        assert error_code(debt(a, aid), 422) == "VALIDATION_ERROR"
        denied = send(
            a,
            "/debts",
            headers={},
            body={
                "counterparty_id": str(bid),
                "amount": 1,
                "direction": "I_OWE",
            },
        )
        assert error_code(denied, 403) == "CSRF_INVALID"
        no_key = a.post(
            FIN + "/debts",
            headers=csrf_headers(a),
            json={"counterparty_id": str(bid), "amount": 1, "direction": "I_OWE"},
        )
        assert error_code(no_key, 422) == "VALIDATION_ERROR"
        assert error_code(guest.get(FIN + "/pairs"), 401) == "AUTH_REQUIRED"

        first = receipt(debt(a, bid, 1, "I_OWE"))
        second = receipt(debt(a, bid, 100000))
        pair = first["pair_id"]
        assert second["pair_id"] == pair
        assert get_pair(a, pair)["balance"] == "99999"
        assert get_pair(b, pair)["balance"] == "-99999"
        assert get_pair(a, pair)["counterparty"]["id"] == str(bid)
        assert (
            error_code(outsider.get(f"{FIN}/pairs/{pair}"), 404) == "RESOURCE_NOT_FOUND"
        )
        assert error_code(history(outsider, pair), 404) == "RESOURCE_NOT_FOUND"
        assert (
            error_code(cancel(outsider, first["operation_id"]), 404)
            == "RESOURCE_NOT_FOUND"
        )
        assert (
            error_code(settlement(outsider, pair, "2", "99999"), 404)
            == "RESOURCE_NOT_FOUND"
        )

        newest = history(a, pair, limit=1).json()
        cursor = newest["next_cursor"]
        oldest = history(a, pair, limit=1, cursor=cursor).json()
        assert [newest["items"][0]["id"], oldest["items"][0]["id"]] == [
            second["operation_id"],
            first["operation_id"],
        ]
        assert newest["pair"] == oldest["pair"] == get_pair(a, pair)
        assert newest["items"][0]["debtor_id"] == str(bid)
        assert oldest["items"][0]["debtor_id"] == str(aid)
        assert newest["items"][0]["created_at"].endswith("+03:00")
        assert oldest["next_cursor"] is None
        assert error_code(history(b, pair, cursor=cursor), 422) == "VALIDATION_ERROR"
        other_pair = receipt(debt(a, cid, 25))["pair_id"]
        assert (
            error_code(history(a, other_pair, cursor=cursor), 422) == "VALIDATION_ERROR"
        )

        first_page = a.get(FIN + "/pairs", params={"limit": 1}).json()
        second_page = a.get(
            FIN + "/pairs", params={"limit": 1, "cursor": first_page["next_cursor"]}
        ).json()
        seen = [first_page["items"][0]["id"], second_page["items"][0]["id"]]
        assert seen == sorted([pair, other_pair]) and second_page["next_cursor"] is None

        receipt(debt(b, aid, 5))
        assert error_code(history(a, pair, cursor=cursor), 409) == "CURSOR_STALE"

        def write():
            for _ in range(6):
                receipt(debt(a, bid, 1))

        with ThreadPoolExecutor(max_workers=1) as workers:
            writer = workers.submit(write)
            for _ in range(8):
                snapshot = history(a, pair).json()
                rows = snapshot["items"]
                balance = sum(
                    int(row["amount"])
                    if row["creditor_id"] == str(aid)
                    else -int(row["amount"])
                    for row in rows
                )
                assert snapshot["pair"]["balance"] == str(balance)
                assert snapshot["pair"]["version"] == str(len(rows))
                assert [int(row["sequence_no"]) for row in rows] == list(
                    range(len(rows), 0, -1)
                )
            writer.result()


def test_settlements_and_cancellation_restore_only_linked_debts(stack: Stack) -> None:
    aid, a = member(stack, "Gamma")
    bid, b = member(stack, "Delta")
    with closing(a), closing(b):
        first = receipt(debt(a, bid, 900))
        pair, first_id = first["pair_id"], first["operation_id"]
        assert error_code(cancel(b, first_id), 403) == "ACCESS_DENIED"
        second_id = receipt(debt(a, bid, 300, "I_OWE"))["operation_id"]
        for version, amount in (("1", "600"), ("2", "599")):
            failed = settlement(a, pair, version, amount)
            assert error_code(failed, 409) == "FINANCE_STATE_CHANGED"
            assert failed.json()["error"]["details"] == {
                "current_version": "2",
                "current_balance": "600",
            }

        key = uuid4()
        first_paid = receipt(settlement(b, pair, "2", "-600", key=key))
        assert first_paid["version"] == "3"
        assert receipt(settlement(b, pair, "2", "-600", key=key)) == first_paid
        page = history(a, pair).json()
        assert page["pair"]["balance"] == "0"
        assert [row["status"] for row in page["items"]] == [
            "ACTIVE",
            "SETTLED",
            "SETTLED",
        ]
        assert page["items"][0]["debtor_id"] == str(bid)
        assert page["items"][0]["creditor_id"] == str(aid)
        assert error_code(settlement(a, pair, "3", "0"), 409) == "ZERO_BALANCE"
        assert error_code(cancel(a, first_id), 409) == "OPERATION_NOT_CANCELLABLE"

        third_id = receipt(debt(a, bid, 20))["operation_id"]
        latest = receipt(settlement(a, pair, "4", "20"))
        assert (
            error_code(cancel(b, first_paid["operation_id"]), 409)
            == "OPERATION_NOT_CANCELLABLE"
        )
        retry_key = uuid4()
        undone = receipt(cancel(b, latest["operation_id"], key=retry_key), 200)
        assert receipt(cancel(b, latest["operation_id"], key=retry_key), 200) == undone
        assert (
            error_code(cancel(a, latest["operation_id"]), 409)
            == "OPERATION_NOT_CANCELLABLE"
        )
        operations = {row["id"]: row for row in history(a, pair).json()["items"]}
        assert latest["operation_id"] not in operations
        assert operations[third_id]["status"] == "ACTIVE"
        assert (
            operations[first_id]["status"]
            == operations[second_id]["status"]
            == "SETTLED"
        )
        assert get_pair(a, pair)["balance"] == "20"
        receipt(cancel(b, first_paid["operation_id"]), 200)
        restored = {
            row["id"]: row["status"] for row in history(a, pair).json()["items"]
        }
        assert restored == {third_id: "ACTIVE", second_id: "ACTIVE", first_id: "ACTIVE"}
        receipt(cancel(a, first_id), 200)
        assert get_pair(a, pair)["balance"] == "-280"
        assert (
            stack.sql(
                "dormeow_finance",
                f"""
            SELECT count(*) FROM settlement_items WHERE settlement_id IN
              ('{latest["operation_id"]}', '{first_paid["operation_id"]}')
        """,
            )
            == "3"
        )
        assert stack.sql(
            "dormeow_finance",
            f"""
            SELECT cancelled_by FROM financial_operations WHERE id = '{first_id}'
        """,
        ) == str(aid)


def test_concurrent_debts_and_restart_preserve_receipts(stack: Stack) -> None:
    aid, a = member(stack, "Last")
    bid, b = member(stack, "First")
    cid, c = member(stack, "Third")
    with closing(a), closing(b), closing(c):
        gate = Barrier(2)
        key = uuid4()
        headers = csrf_headers(a)
        body = {"counterparty_id": str(bid), "amount": 12, "direction": "OWED_TO_ME"}

        def create():
            gate.wait(5)
            return send(a, "/debts", body=body, key=key, headers=headers)

        with ThreadPoolExecutor(max_workers=2) as workers:
            first = workers.submit(create)
            second = workers.submit(create)
            first, second = receipt(first.result()), receipt(second.result())
        assert first == second and first["version"] == "1"

        gate = Barrier(2)

        def another(client, user_id):
            gate.wait(5)
            return debt(client, user_id, 8)

        # Use another pair for the first-creation race with two distinct commands.
        with ThreadPoolExecutor(max_workers=2) as workers:
            response_a = workers.submit(another, a, cid)
            response_c = workers.submit(another, c, aid)
            one, two = receipt(response_a.result()), receipt(response_c.result())
        assert one["pair_id"] == two["pair_id"] and {
            one["version"],
            two["version"],
        } == {"1", "2"}
        pair_id = first["pair_id"]
        assert error_code(debt(a, bid, 13, key=key), 409) == "IDEMPOTENCY_CONFLICT"
        assert error_code(debt(a, cid, 12, key=key), 409) == "IDEMPOTENCY_CONFLICT"
        assert get_pair(a, pair_id)["version"] == "1"

        stack.compose("restart", "backend")
        stack.assert_health(200, {"status": "ok"})
        a.base_url = f"http://{stack.compose('port', 'frontend', '8080')}"
        assert receipt(debt(a, bid, 12, key=key)) == first
        assert len(history(a, pair_id).json()["items"]) == 1

        cross_key, gate, headers = uuid4(), Barrier(2), csrf_headers(a)

        def conflicting(other):
            gate.wait(5)
            return send(
                a,
                "/debts",
                key=cross_key,
                headers=headers,
                body={
                    "counterparty_id": str(other),
                    "amount": 1,
                    "direction": "OWED_TO_ME",
                },
            )

        with ThreadPoolExecutor(max_workers=2) as workers:
            results = sorted(
                workers.map(conflicting, (bid, cid)), key=lambda item: item.status_code
            )
        receipt(results[0])
        assert error_code(results[1], 409) == "IDEMPOTENCY_CONFLICT"
        stack.sql(
            "dormeow_auth",
            f"UPDATE sessions SET revoked_at = now() WHERE user_id = '{aid}'",
        )
        assert error_code(debt(a, bid, 12, key=key), 401) == "AUTH_REQUIRED"


def test_rollback_does_not_leave_pair_operation_or_key(stack: Stack) -> None:
    aid, a = member(stack, "Rollback Actor")
    bid, b = member(stack, "Rollback Partner")
    key = uuid4()
    marker = "synthetic-private-reason-" + uuid4().hex
    with closing(a), closing(b):
        stack.sql(
            "dormeow_finance",
            f"""
            CREATE FUNCTION fixture_reject_receipt() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                IF NEW.request_key = '{key}' THEN RAISE EXCEPTION 'test receipt failure'; END IF;
                RETURN NEW;
            END; $$;
            CREATE TRIGGER fixture_receipt BEFORE INSERT ON idempotency_keys
            FOR EACH ROW EXECUTE FUNCTION fixture_reject_receipt();
        """,
        )
        try:
            failed = debt(a, bid, key=key, reason=marker)
            assert error_code(failed, 500) == "INTERNAL_ERROR"
            assert (
                marker not in failed.text and "test receipt failure" not in failed.text
            )
            assert (
                stack.sql(
                    "dormeow_finance",
                    f"""
                SELECT (SELECT count(*) FROM financial_pairs WHERE '{aid}'::uuid IN (user_a_id, user_b_id)),
                       (SELECT count(*) FROM financial_operations WHERE creator_id = '{aid}'),
                       (SELECT count(*) FROM idempotency_keys WHERE request_key = '{key}')
            """,
                )
                == "0|0|0"
            )
        finally:
            stack.sql(
                "dormeow_finance",
                "DROP TRIGGER fixture_receipt ON idempotency_keys; DROP FUNCTION fixture_reject_receipt()",
            )
        assert receipt(debt(a, bid, key=key, reason=marker))["version"] == "1"
        assert marker not in stack.compose("logs", "--no-color", "backend")


def test_requires_completed_profiles_for_both_participants(stack: Stack) -> None:
    _, actor = member(stack, "Allowed")
    pending_id, pending = identity(stack, active=False)
    incomplete_id, incomplete = identity(stack)
    with closing(actor), closing(pending), closing(incomplete):
        assert error_code(pending.get(FIN + "/pairs"), 403) == "ACCOUNT_PENDING"
        assert error_code(incomplete.get(FIN + "/pairs"), 403) == "PROFILE_REQUIRED"
        assert error_code(debt(actor, pending_id), 404) == "RESOURCE_NOT_FOUND"
        assert error_code(debt(actor, incomplete_id), 404) == "RESOURCE_NOT_FOUND"
