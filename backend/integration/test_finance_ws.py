import json
from contextlib import closing
from secrets import token_urlsafe
from uuid import uuid4

import pytest
from websockets.exceptions import ConnectionClosedError, InvalidStatus
from websockets.sync.client import connect

from backend.integration import test_compose
from backend.integration.test_auth import ORIGIN, browser, error_code, run_cli
from backend.integration.test_finance import debt, get_pair, identity, member, receipt

Stack = test_compose.Stack
stack = test_compose.stack


def open_socket(stack: Stack, client=None, *, origin=ORIGIN, query=""):
    headers = {}
    if client is not None and (token := client.cookies.get("dormeow_session")):
        headers["Cookie"] = f"dormeow_session={token}"
    address = stack.compose("port", "frontend", "8080")
    return connect(
        f"ws://{address}/ws/v1/finance{query}",
        origin=origin,
        additional_headers=headers,
        open_timeout=6,
        close_timeout=2,
        proxy=None,
    )


def expect_close(socket, code: int) -> None:
    with pytest.raises(ConnectionClosedError) as disconnected:
        socket.recv(timeout=8)
    assert disconnected.value.rcvd is not None
    assert disconnected.value.rcvd.code == code


def expect_event(socket, result: dict) -> None:
    assert json.loads(socket.recv(timeout=6)) == {
        "type": "finance.updated",
        "pair_id": result["pair_id"],
        "version": result["version"],
    }


def test_handshake_rejects_auth_origin_and_url_credentials(stack: Stack) -> None:
    _, a = member(stack, "Verified")
    _, pending = identity(stack, active=False)
    _, incomplete = identity(stack)
    marker = "synthetic-query-" + uuid4().hex
    with closing(a), closing(pending), closing(incomplete):
        for client, origin, query, code in (
            (None, ORIGIN, "", 401),
            (pending, ORIGIN, "", 403),
            (incomplete, ORIGIN, "", 403),
            (a, "https://foreign.invalid", "", 403),
            (a, None, "", 403),
            (a, ORIGIN, f"?token={marker}", 403),
        ):
            with pytest.raises(InvalidStatus) as denied:
                open_socket(stack, client, origin=origin, query=query)
            assert denied.value.response.status_code == code
        with open_socket(stack, a) as live:
            assert live.ping().wait(3)
        logs = stack.compose("logs", "--no-color", "backend")
        assert marker not in logs
        assert a.cookies["dormeow_session"] not in logs


def test_delivery_to_new_pair_tabs_and_no_duplicate_or_rollback_event(
    stack: Stack,
) -> None:
    _, a = member(stack, "Author")
    bid, b = member(stack, "Partner")
    _, c = member(stack, "Unrelated")
    marker = "synthetic-private-reason-" + uuid4().hex
    key, failed_key = uuid4(), uuid4()
    with (
        closing(a),
        closing(b),
        closing(c),
        open_socket(stack, a) as first,
        open_socket(stack, a) as second,
        open_socket(stack, b) as other,
        open_socket(stack, c) as outsider,
    ):
        recorded = receipt(debt(a, bid, key=key, reason=marker))
        for tab in (first, second, other):
            expect_event(tab, recorded)
        with pytest.raises(TimeoutError):
            outsider.recv(timeout=0.4)
        assert receipt(debt(a, bid, key=key, reason=marker)) == recorded

        stack.sql(
            "dormeow_finance",
            f"""
            CREATE FUNCTION ws_fixture_reject_receipt() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                IF NEW.request_key = '{failed_key}' THEN RAISE EXCEPTION 'test receipt failure'; END IF;
                RETURN NEW;
            END; $$;
            CREATE TRIGGER ws_fixture_receipt BEFORE INSERT ON idempotency_keys
            FOR EACH ROW EXECUTE FUNCTION ws_fixture_reject_receipt();
        """,
        )
        try:
            assert (
                error_code(debt(a, bid, key=failed_key, reason=marker), 500)
                == "INTERNAL_ERROR"
            )
        finally:
            stack.sql(
                "dormeow_finance",
                "DROP TRIGGER ws_fixture_receipt ON idempotency_keys; DROP FUNCTION ws_fixture_reject_receipt()",
            )

        for tab in (first, second, other):
            with pytest.raises(TimeoutError):
                tab.recv(timeout=0.2)

        next_receipt = receipt(debt(a, bid))
        assert next_receipt["version"] == "2"
        for tab in (first, second, other):
            expect_event(tab, next_receipt)
            with pytest.raises(TimeoutError):
                tab.recv(timeout=0.2)
        with pytest.raises(TimeoutError):
            outsider.recv(timeout=0.4)
        assert marker not in stack.compose("logs", "--no-color", "backend")


def test_revocation_via_cli_and_loss_of_profile_close_idle_sockets(
    stack: Stack,
) -> None:
    aid, a = member(stack, "Subject")
    bid, b = member(stack, "Another")
    admin = f"operator-{uuid4().hex}"
    password, new_password = token_urlsafe(18), token_urlsafe(18)
    run_cli(stack, "bootstrap-admin", admin, passwords=[password, password])
    with (
        closing(a),
        closing(b),
        open_socket(stack, a) as revoked,
        open_socket(stack, b) as incomplete,
    ):
        run_cli(
            stack,
            "reset-password",
            "--admin",
            admin,
            str(aid),
            "--identity-verified",
            passwords=[password, new_password, new_password],
        )
        stack.sql("dormeow_auth", f"DELETE FROM profiles WHERE user_id = '{bid}'")
        expect_close(revoked, 4401)
        expect_close(incomplete, 4403)


def test_expired_session_and_unexpected_message_close_connections(stack: Stack) -> None:
    aid, a = member(stack, "Expiring")
    _, b = member(stack, "Sender")
    with (
        closing(a),
        closing(b),
        open_socket(stack, a) as expiring,
        open_socket(stack, b) as sender,
    ):
        stack.sql(
            "dormeow_auth",
            f"""
            UPDATE sessions SET created_at = now() - interval '720 hours', expires_at = now()
            WHERE user_id = '{aid}'
        """,
        )
        sender.send('{"type":"subscribe"}')
        expect_close(sender, 1008)
        expect_close(expiring, 4401)


def test_disconnect_restart_and_reconnect_keep_finance_durable(stack: Stack) -> None:
    _, a = member(stack, "Reconnect")
    bid, b = member(stack, "Recipient")
    with closing(a), closing(b):
        with open_socket(stack, a) as old:
            first = receipt(debt(a, bid, 3))
            expect_event(old, first)
        missed = receipt(debt(a, bid, 4))
        assert missed["version"] == "2"
        assert get_pair(a, first["pair_id"])["balance"] == "7"

        with open_socket(stack, a) as active:
            stack.compose("restart", "backend")
            expect_close(active, 1012)
        stack.assert_health(200, {"status": "ok"})
        with browser(stack) as resumed:
            resumed.cookies.update(a.cookies)
            with open_socket(stack, resumed) as live:
                assert get_pair(resumed, first["pair_id"])["version"] == "2"
                expect_event(live, receipt(debt(resumed, bid, 5)))
                assert get_pair(resumed, first["pair_id"])["balance"] == "12"
