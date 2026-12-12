import argparse
import sys
from collections.abc import Sequence
from uuid import UUID

from sqlalchemy.exc import SQLAlchemyError

from backend.app.auth.application import utc_now
from backend.app.quotes.application import DailyQuoteSelector
from backend.app.quotes.domain import JournalUnavailable
from backend.app.quotes.infrastructure import quotes_transaction
from backend.app.quotes.lifecycle import deletion_journal


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Offline QUOTES deletion journal operations"
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser(
        "init-new", help="Initialize the journal for a fresh QUOTES database"
    )
    commands.add_parser("checkpoint", help="Read the verified journal head")
    reconcile = commands.add_parser(
        "reconcile-live", help="Resolve pending deletions against the original database"
    )
    reconcile.add_argument("--original-db", action="store_true", required=True)
    restore = commands.add_parser(
        "restore", help="Apply confirmed deletions to an offline restored copy"
    )
    restore.add_argument("--expected-head", required=True)
    args = parser.parse_args(argv)
    journal = deletion_journal()

    try:
        if args.command == "init-new":
            with quotes_transaction() as repository:
                if (
                    repository.state(lock=True).last_scheduled_at
                    or repository.has_quotes()
                ):
                    raise JournalUnavailable
                journal.initialize()
            print("Deletion journal initialized.")
            return 0

        with journal.locked() as log:
            if args.command == "checkpoint":
                log.require_clean()
                print(log.head)
                return 0
            if args.command == "reconcile-live":
                with quotes_transaction() as repository:
                    repository.state(lock=True)
                    if repository.contains_any(list(log.deleted)):
                        raise JournalUnavailable
                    outcomes = {
                        event: (quote, repository.quote(quote) is not None)
                        for event, quote in log.pending.items()
                    }
                for event, (quote, exists) in outcomes.items():
                    log.append("ABORTED" if exists else "COMMITTED", event, quote)
                print("Original database checked. Journal reconciled.")
                return 0

            log.require_clean()
            if args.expected_head != log.head:
                raise JournalUnavailable
            ids: list[UUID] = list(log.deleted)
            with quotes_transaction() as repository:
                state = repository.state(lock=True)
                count = (
                    DailyQuoteSelector().remove(repository, state, ids, utc_now())
                    if ids
                    else 0
                )
                if repository.contains_any(ids):
                    raise JournalUnavailable
            print(f"Confirmed deletions applied. Removed rows: {count}.")
            return 0
    except (JournalUnavailable, SQLAlchemyError, KeyError, OSError):
        print(
            "QUOTES operation blocked. Check the journal and offline recovery procedure.",
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
