from contextlib import closing
from pathlib import PurePosixPath

from backend.integration import test_compose
from backend.integration.test_auth import browser, error_code
from backend.integration.test_finance import member
from backend.integration.test_quotes import QUOTES, add, created, daily

Stack = test_compose.Stack
stack = test_compose.stack
JOURNAL = PurePosixPath("/var/lib/dormeow/quote-journal/deletions.jsonl")
CRASH = """
import os
import sys
from uuid import UUID
from backend.app.auth.application import utc_now
from backend.app.quotes.application import DailyQuoteSelector
from backend.app.quotes.infrastructure import quotes_transaction
from backend.app.quotes.lifecycle import deletion_journal

mode, raw_id = sys.argv[1:]
quote_id = UUID(raw_id)
with deletion_journal().locked() as log:
    log.require_clean()
    with quotes_transaction() as repository:
        state = repository.state(lock=True)
        log.begin(quote_id)
        DailyQuoteSelector().remove(repository, state, [quote_id], utc_now())
        if mode == "before-commit":
            os._exit(71)
    os._exit(72)
"""


def run_backend(stack: Stack, *command: str, exit_code: int = 0) -> str:
    return stack.compose(
        "run",
        "--no-deps",
        "--rm",
        "backend",
        *command,
        expected_exit=exit_code,
    )


def cli(stack: Stack, *arguments: str, exit_code: int = 0) -> str:
    return run_backend(
        stack, "python", "-m", "backend.app.quotes.cli", *arguments, exit_code=exit_code
    )


def start_backend(stack: Stack, ready: bool) -> None:
    stack.compose("up", "-d", "--no-deps", "backend")
    stack.assert_health(
        200 if ready else 503, {"status": "ok" if ready else "unavailable"}
    )


def test_real_dump_restore_and_two_process_crash_windows(stack: Stack) -> None:
    aid, a = member(stack, "Recovery Member")
    with closing(a):
        keep = created(add(a, aid, "synthetic rollback survivor"))
        victim = created(add(a, aid, "synthetic deleted quote"))
        dump = stack.compose(
            "exec",
            "-T",
            "db",
            "pg_dump",
            "-U",
            "postgres",
            "-d",
            "dormeow_quotes",
            "--clean",
            "--if-exists",
            "--no-owner",
        )
        stack.compose("stop", "backend")
        original_head = cli(stack, "checkpoint")

        run_backend(
            stack, "python", "-c", CRASH, "before-commit", keep["id"], exit_code=71
        )
        assert (
            stack.sql(
                "dormeow_quotes",
                f"SELECT count(*) FROM quotes WHERE id = '{keep['id']}'",
            )
            == "1"
        )
        assert "blocked" in cli(
            stack, "restore", "--expected-head", original_head, exit_code=1
        )
        assert "reconciled" in cli(stack, "reconcile-live", "--original-db")

        run_backend(
            stack, "python", "-c", CRASH, "after-commit", victim["id"], exit_code=72
        )
        assert (
            stack.sql(
                "dormeow_quotes",
                f"SELECT count(*) FROM quotes WHERE id = '{victim['id']}'",
            )
            == "0"
        )
        assert "blocked" in cli(stack, "checkpoint", exit_code=1)

        start_backend(stack, ready=False)
        with browser(stack) as pending:
            pending.cookies.update(a.cookies)
            assert (
                error_code(pending.get(f"{QUOTES}/daily"), 503) == "SERVICE_UNAVAILABLE"
            )
        stack.compose("stop", "backend")

        assert "reconciled" in cli(stack, "reconcile-live", "--original-db")
        trusted_head = cli(stack, "checkpoint")
        assert len(trusted_head) == 64 and trusted_head != original_head
        stack.compose(
            "exec",
            "-T",
            "db",
            "psql",
            "-Xq",
            "-v",
            "ON_ERROR_STOP=1",
            "-U",
            "postgres",
            "-d",
            "dormeow_quotes",
            input_text=dump + "\n",
        )
        assert (
            stack.sql(
                "dormeow_quotes",
                f"SELECT count(*) FROM quotes WHERE id = '{victim['id']}'",
            )
            == "1"
        )

        start_backend(stack, ready=False)
        with browser(stack) as stale:
            stale.cookies.update(a.cookies)
            assert error_code(stale.get(QUOTES), 503) == "SERVICE_UNAVAILABLE"
        stack.compose("stop", "backend")
        assert "blocked" in cli(stack, "reconcile-live", "--original-db", exit_code=1)
        assert "blocked" in cli(
            stack, "restore", "--expected-head", original_head, exit_code=1
        )
        assert "Removed rows: 1" in cli(
            stack, "restore", "--expected-head", trusted_head
        )
        assert "Removed rows: 0" in cli(
            stack, "restore", "--expected-head", trusted_head
        )

        start_backend(stack, ready=True)
        with browser(stack) as restored:
            restored.cookies.update(a.cookies)
            assert daily(restored)["id"] == keep["id"]
            assert (
                error_code(restored.get(f"{QUOTES}/{victim['id']}"), 404)
                == "RESOURCE_NOT_FOUND"
            )
        assert (
            stack.sql(
                "dormeow_quotes",
                f"SELECT count(*) FROM quotes WHERE id = '{victim['id']}'",
            )
            == "0"
        )


def test_missing_or_corrupt_journal_blocks_quotes_and_readiness(stack: Stack) -> None:
    _, client = member(stack, "Journal Reader")
    renamed = str(JOURNAL) + ".test-backup"
    path = str(JOURNAL)
    with closing(client):
        stack.compose("exec", "-T", "backend", "mv", path, renamed)
        try:
            assert error_code(client.get(QUOTES), 503) == "SERVICE_UNAVAILABLE"
            assert client.get("/health").status_code == 503
        finally:
            stack.compose("exec", "-T", "backend", "mv", renamed, path)
        assert client.get("/health").status_code == 200

        stack.compose("exec", "-T", "backend", "cp", path, renamed)
        try:
            stack.compose(
                "exec",
                "-T",
                "backend",
                "python",
                "-c",
                "from pathlib import Path; import sys; "
                "with_file = Path(sys.argv[1]); "
                "with_file.write_bytes(with_file.read_bytes() + b'torn row')",
                path,
            )
            assert error_code(client.get(QUOTES), 503) == "SERVICE_UNAVAILABLE"
            assert client.get("/health").status_code == 503
        finally:
            stack.compose("exec", "-T", "backend", "mv", renamed, path)
        assert client.get("/health").status_code == 200
