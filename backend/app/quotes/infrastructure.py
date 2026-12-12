from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from backend.app.quotes.domain import STATE_ID, DailyState, Quote
from backend.app.shared.infrastructure.database import get_session_factory

COLUMNS = "id, author_id, creator_id, text, sequence_no, created_at, updated_at"


class PostgresQuotesRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    def state(self, *, lock: bool = False) -> DailyState:
        locking = "FOR UPDATE" if lock else ""
        row = (
            self.db.execute(
                text(f"""
            SELECT quote_id, selected_at, last_scheduled_at FROM daily_quote_state
            WHERE id = :id {locking}
        """),
                {"id": STATE_ID},
            )
            .mappings()
            .one()
        )
        return DailyState(**row)

    def quote(self, quote_id: UUID) -> Quote | None:
        row = (
            self.db.execute(
                text(f"SELECT {COLUMNS} FROM quotes WHERE id = :id"), {"id": quote_id}
            )
            .mappings()
            .one_or_none()
        )
        return Quote(**row) if row is not None else None

    def page(
        self, author: UUID | None, before: tuple[datetime, int] | None, limit: int
    ) -> list[Quote]:
        filters = []
        params = {"limit": limit}
        if author is not None:
            filters.append("author_id = :author")
            params["author"] = author
        if before is not None:
            filters.append("(created_at, sequence_no) < (:created, :sequence)")
            params["created"], params["sequence"] = before
        where = " WHERE " + " AND ".join(filters) if filters else ""
        rows = self.db.execute(
            text(f"""
            SELECT {COLUMNS} FROM quotes {where}
            ORDER BY created_at DESC, sequence_no DESC LIMIT :limit
        """),
            params,
        ).mappings()
        return [Quote(**row) for row in rows]

    def create(self, author: UUID, creator: UUID, content: str, now: datetime) -> Quote:
        row = (
            self.db.execute(
                text(f"""
            INSERT INTO quotes (author_id, creator_id, text, created_at)
            VALUES (:author, :creator, :content, :now) RETURNING {COLUMNS}
        """),
                {"author": author, "creator": creator, "content": content, "now": now},
            )
            .mappings()
            .one()
        )
        return Quote(**row)

    def edit(self, quote_id: UUID, content: str, now: datetime) -> Quote:
        row = (
            self.db.execute(
                text(f"""
            UPDATE quotes SET text = :content, updated_at = GREATEST(created_at, :now)
            WHERE id = :quote RETURNING {COLUMNS}
        """),
                {"quote": quote_id, "content": content, "now": now},
            )
            .mappings()
            .one()
        )
        return Quote(**row)

    def select(
        self,
        quote_id: UUID | None,
        now: datetime,
        reason: str,
        boundary: datetime | None,
    ) -> None:
        self.db.execute(
            text("""
            UPDATE daily_quote_state SET quote_id = :quote, selected_at = :selected,
                selection_reason = :reason, last_scheduled_at = COALESCE(:boundary, last_scheduled_at)
            WHERE id = :id
        """),
            {
                "quote": quote_id,
                "selected": now if quote_id else None,
                "reason": reason if quote_id else "EMPTY",
                "boundary": boundary,
                "id": STATE_ID,
            },
        )

    def advance(self, boundary: datetime) -> None:
        self.db.execute(
            text("UPDATE daily_quote_state SET last_scheduled_at = :at WHERE id = :id"),
            {"id": STATE_ID, "at": boundary},
        )

    def latest(
        self, begin: datetime, end: datetime, excluded: list[UUID]
    ) -> UUID | None:
        return self.db.execute(
            text("""
            SELECT id FROM quotes WHERE created_at >= :begin AND created_at < :end
              AND NOT (id = ANY(CAST(:excluded AS uuid[])))
            ORDER BY created_at DESC, sequence_no DESC LIMIT 1
        """),
            {"begin": begin, "end": end, "excluded": excluded},
        ).scalar_one_or_none()

    def candidates(self, end: datetime, excluded: list[UUID]) -> list[UUID]:
        return list(
            self.db.execute(
                text("""
            SELECT id FROM quotes WHERE created_at < :end
              AND NOT (id = ANY(CAST(:excluded AS uuid[])))
            ORDER BY id
        """),
                {"end": end, "excluded": excluded},
            ).scalars()
        )

    def delete(self, quotes: list[UUID]) -> int:
        return self.db.execute(
            text("DELETE FROM quotes WHERE id = ANY(:ids)"), {"ids": quotes}
        ).rowcount

    def contains_any(self, quotes: list[UUID]) -> bool:
        return (
            bool(quotes)
            and self.db.execute(
                text("SELECT EXISTS(SELECT 1 FROM quotes WHERE id = ANY(:ids))"),
                {"ids": quotes},
            ).scalar_one()
        )

    def has_quotes(self) -> bool:
        return self.db.execute(text("SELECT EXISTS(SELECT 1 FROM quotes)")).scalar_one()


@contextmanager
def quotes_transaction(*, snapshot: bool = False) -> Iterator[PostgresQuotesRepository]:
    with get_session_factory("quotes").begin() as db:
        if snapshot:
            db.execute(
                text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            )
        yield PostgresQuotesRepository(db)
