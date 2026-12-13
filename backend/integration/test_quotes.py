import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, datetime, timedelta
from threading import Barrier
from uuid import uuid4

from backend.integration import test_compose
from backend.integration.test_auth import browser, csrf_headers, error_code
from backend.integration.test_finance import identity, member

Stack = test_compose.Stack
stack = test_compose.stack
QUOTES = "/api/v1/quotes"
SCHEDULE = """
from datetime import datetime
import sys
from backend.app.auth.infrastructure import get_auth_service
from backend.app.quotes.application import DailyQuoteSelector, QuoteService
from backend.app.quotes.infrastructure import quotes_transaction
from backend.app.quotes.lifecycle import deletion_journal
service = QuoteService(
    get_auth_service(), quotes_transaction, deletion_journal(),
    DailyQuoteSelector(lambda options: options[0]), lambda: datetime.fromisoformat(sys.argv[1]),
)
try:
    service.schedule_latest()
except Exception:
    raise SystemExit("isolated scheduler failure")
"""


def add(client, author, content):
    return client.post(
        QUOTES,
        json={"author_id": str(author), "text": content},
        headers=csrf_headers(client),
    )


def remove(client, quote_id):
    return client.delete(f"{QUOTES}/{quote_id}", headers=csrf_headers(client))


def created(response):
    assert response.status_code == 201, response.text
    return response.json()


def daily(client):
    response = client.get(f"{QUOTES}/daily")
    assert response.status_code == 200, response.text
    return response.json()["quote"]


def schedule(stack: Stack, now: datetime, *, exit_code=0):
    return stack.compose(
        "exec",
        "-T",
        "backend",
        "python",
        "-c",
        SCHEDULE,
        now.isoformat(),
        expected_exit=exit_code,
    )


def test_rejected_quote_deletion_preserves_daily_and_journal(stack: Stack) -> None:
    aid, creator = member(stack, "Deletion creator")
    bid, author = member(stack, "Deletion author")
    with closing(creator), closing(author):
        item = created(add(creator, bid, "Synthetic deletion protection"))
        path = f"{QUOTES}/{item['id']}"
        before = stack.compose("exec", "-T", "backend", "sha256sum", "/var/lib/dormeow/quote-journal/head")
        assert error_code(author.delete(path, headers=csrf_headers(creator)), 403) == "CSRF_INVALID"
        assert daily(creator)["id"] == item["id"]
        assert stack.compose(
            "exec", "-T", "backend", "sha256sum", "/var/lib/dormeow/quote-journal/head",
        ) == before
        assert remove(author, item["id"]).status_code == 204
        assert error_code(creator.get(path), 404) == "RESOURCE_NOT_FOUND"
        assert remove(creator, item["id"]).status_code == 404


def test_quotes_http_contract_and_rights(stack: Stack) -> None:
    aid, a = member(stack, "Quote Creator")
    bid, b = member(stack, "Quote Author")
    _, c = member(stack, "Other Member")
    pid, pending = identity(stack, active=False)
    iid, incomplete = identity(stack)
    with (
        closing(a),
        closing(b),
        closing(c),
        closing(pending),
        closing(incomplete),
        browser(stack) as guest,
    ):
        assert daily(a) is None
        for client, status, code in (
            (guest, 401, "AUTH_REQUIRED"),
            (pending, 403, "ACCOUNT_PENDING"),
            (incomplete, 403, "PROFILE_REQUIRED"),
        ):
            assert error_code(client.get(QUOTES), status) == code
            assert error_code(add(client, aid, "fixture"), status) == code
        for missing in (pid, iid, uuid4()):
            assert error_code(add(a, missing, "fixture"), 404) == "RESOURCE_NOT_FOUND"
        for text in ("", " " * 8, "q" * 1001):
            assert error_code(add(a, aid, text), 422) == "VALIDATION_ERROR"
        refused = a.post(QUOTES, json={"author_id": str(aid), "text": "fixture"})
        assert error_code(refused, 403) == "CSRF_INVALID"
        assert (
            error_code(
                a.post(
                    QUOTES,
                    json={"author_id": str(aid), "text": "fixture"},
                    headers={**csrf_headers(a), "Origin": "https://foreign.invalid"},
                ),
                403,
            )
            == "CSRF_INVALID"
        )

        own = created(add(a, aid, "q"))
        assert own["author_id"] == own["creator_id"] == str(aid)
        other = created(add(a, bid, "Я" * 1000))
        duplicate = created(add(a, bid, "Я" * 1000))
        assert other["id"] != duplicate["id"]
        assert duplicate["author_id"] == str(bid) and duplicate["creator_id"] == str(
            aid
        )
        assert set(duplicate["author"]) == {"id", "display_name", "avatar_key"}
        assert (
            duplicate["created_at"].endswith("+03:00")
            and duplicate["updated_at"] is None
        )
        assert daily(a) == duplicate
        path = f"{QUOTES}/{duplicate['id']}"
        original_seq = stack.sql(
            "dormeow_quotes",
            f"SELECT sequence_no FROM quotes WHERE id = '{duplicate['id']}'",
        )
        for client in (b, c):
            denied = client.patch(
                path, json={"text": "forbidden"}, headers=csrf_headers(client)
            )
            assert error_code(denied, 403) == "ACCESS_DENIED"
        assert error_code(remove(c, duplicate["id"]), 403) == "ACCESS_DENIED"
        assert (
            error_code(a.patch(path, json={"text": "fixture"}, headers={}), 403)
            == "CSRF_INVALID"
        )
        assert error_code(a.delete(path), 403) == "CSRF_INVALID"

        html = "<b>synthetic plain text</b>"
        updated = a.patch(path, json={"text": html}, headers=csrf_headers(a))
        assert updated.status_code == 200 and updated.json()["text"] == html
        for field in ("id", "author_id", "creator_id", "created_at"):
            assert updated.json()[field] == duplicate[field]
        assert updated.json()["updated_at"].endswith("+03:00")
        assert daily(a)["id"] == duplicate["id"]
        assert (
            stack.sql(
                "dormeow_quotes",
                f"SELECT sequence_no FROM quotes WHERE id = '{duplicate['id']}'",
            )
            == original_seq
        )

        params = {"author_id": str(bid), "limit": 1}
        page = a.get(QUOTES, params=params).json()
        assert [item["id"] for item in page["items"]] == [duplicate["id"]]
        cursor = page["next_cursor"]
        next_page = a.get(QUOTES, params={**params, "cursor": cursor}).json()
        assert [item["id"] for item in next_page["items"]] == [other["id"]]
        assert next_page["next_cursor"] is None
        for client, invalid_params in (
            (b, {**params, "cursor": cursor}),
            (a, {"cursor": cursor}),
            (a, {**params, "cursor": "not-valid"}),
        ):
            assert (
                error_code(client.get(QUOTES, params=invalid_params), 422)
                == "VALIDATION_ERROR"
            )
        assert [item["id"] for item in a.get(QUOTES).json()["items"]][:3] == [
            duplicate["id"],
            other["id"],
            own["id"],
        ]

        assert remove(b, duplicate["id"]).status_code == 204
        assert daily(a)["id"] == other["id"]
        assert error_code(a.get(path), 404) == "RESOURCE_NOT_FOUND"
        assert (
            stack.sql(
                "dormeow_quotes",
                f"SELECT count(*) FROM quotes WHERE id = '{duplicate['id']}'",
            )
            == "0"
        )
        assert remove(a, other["id"]).status_code == 204
        assert remove(a, own["id"]).status_code == 204
        assert daily(a) is None


def test_scheduler_boundary_and_restart_preserve_state(stack: Stack) -> None:
    aid, a = member(stack, "Schedule Author")
    with closing(a):
        first = created(add(a, aid, "lower sequence"))
        winner = created(add(a, aid, "higher sequence"))
        after = created(add(a, aid, "exactly at boundary"))
        # Use a historical controlled boundary. Selection ignores rows at and after it.
        boundary = datetime(2026, 10, 4, 9, tzinfo=UTC)
        stamp = (boundary - timedelta(hours=12)).isoformat()
        stack.sql(
            "dormeow_quotes",
            f"""
            UPDATE quotes SET created_at = '{stamp}' WHERE id IN ('{first["id"]}', '{winner["id"]}');
            UPDATE quotes SET created_at = '{boundary.isoformat()}' WHERE id = '{after["id"]}';
            UPDATE daily_quote_state SET quote_id = '{first["id"]}', last_scheduled_at = NULL,
             selected_at = '{stamp}', selection_reason = 'NEW_QUOTE';
        """,
        )
        schedule(stack, boundary + timedelta(minutes=45))
        assert daily(a)["id"] == winner["id"]
        assert (
            stack.sql(
                "dormeow_quotes", "SELECT selection_reason FROM daily_quote_state"
            )
            == "SCHEDULED_LATEST"
        )
        schedule(stack, boundary + timedelta(hours=4))
        assert daily(a)["id"] == winner["id"]

        new = created(add(a, aid, "selected after missed boundary"))
        stack.sql(
            "dormeow_quotes", "UPDATE daily_quote_state SET last_scheduled_at = NULL"
        )
        stack.compose("restart", "backend")
        stack.assert_health(200, {"status": "ok"})
        with browser(stack) as resumed:
            resumed.cookies.update(a.cookies)
            assert daily(resumed)["id"] == new["id"]
            assert (
                stack.sql(
                    "dormeow_quotes",
                    "SELECT last_scheduled_at IS NOT NULL FROM daily_quote_state",
                )
                == "t"
            )
            stack.compose("restart", "db")
            stack.assert_health(200, {"status": "ok"})
            assert daily(resumed)["id"] == new["id"]


def test_concurrent_schedule_create_delete_and_failed_transactions(
    stack: Stack,
) -> None:
    aid, a = member(stack, "Concurrent Author")
    with closing(a):
        old = created(add(a, aid, "pending removal"))
        now = datetime.now(UTC)
        stack.sql(
            "dormeow_quotes",
            """
            UPDATE daily_quote_state SET selected_at = now() - interval '13 hours',
                last_scheduled_at = NULL
        """,
        )
        gate = Barrier(3)

        def run(action):
            gate.wait(timeout=6)
            return action()

        with ThreadPoolExecutor(max_workers=3) as pool:
            selection = pool.submit(run, lambda: schedule(stack, now))
            write = pool.submit(run, lambda: add(a, aid, "concurrent creation"))
            deletion = pool.submit(run, lambda: remove(a, old["id"]))
            selection.result()
            fresh = created(write.result())
            assert deletion.result().status_code == 204
        assert daily(a)["id"] == fresh["id"]

        marker = "synthetic-rollback-" + uuid4().hex
        stack.sql(
            "dormeow_quotes",
            """
            CREATE FUNCTION test_fail_quotes() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                IF TG_OP = 'DELETE' OR NEW.selection_reason = 'NEW_QUOTE'
                    OR NEW.last_scheduled_at IS NOT NULL THEN
                    RAISE EXCEPTION 'synthetic mutation failure';
                END IF;
                RETURN NEW;
            END; $$;
            CREATE TRIGGER test_daily BEFORE UPDATE ON daily_quote_state
                FOR EACH ROW EXECUTE FUNCTION test_fail_quotes();
            CREATE TRIGGER test_delete BEFORE DELETE ON quotes
                FOR EACH ROW EXECUTE FUNCTION test_fail_quotes();
        """,
        )
        try:
            before = stack.sql("dormeow_quotes", "SELECT count(*) FROM quotes")
            assert error_code(add(a, aid, marker), 500) == "INTERNAL_ERROR"
            assert error_code(remove(a, fresh["id"]), 500) == "INTERNAL_ERROR"
            assert stack.sql("dormeow_quotes", "SELECT count(*) FROM quotes") == before
            assert daily(a)["id"] == fresh["id"]
            before_boundary = stack.sql(
                "dormeow_quotes", "SELECT last_scheduled_at FROM daily_quote_state"
            )
            schedule(stack, now + timedelta(days=1), exit_code=1)
            assert (
                stack.sql(
                    "dormeow_quotes", "SELECT last_scheduled_at FROM daily_quote_state"
                )
                == before_boundary
            )
        finally:
            stack.sql(
                "dormeow_quotes",
                """
                DROP TRIGGER test_daily ON daily_quote_state;
                DROP TRIGGER test_delete ON quotes;
                DROP FUNCTION test_fail_quotes();
            """,
            )
        log = stack.compose(
            "exec",
            "-T",
            "backend",
            "cat",
            "/var/lib/dormeow/quote-journal/deletions.jsonl",
        )
        records = [json.loads(line) for line in log.splitlines()]
        assert [row["phase"] for row in records if row["quote_id"] == fresh["id"]] == [
            "INTENT",
            "ABORTED",
        ]
        assert all(
            set(row) == {"phase", "quote_id", "event_id", "at", "previous"}
            for row in records
        )
        assert marker not in stack.compose("logs", "--no-color", "backend", "db")
