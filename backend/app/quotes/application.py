from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from secrets import choice
from typing import Protocol
from uuid import UUID

from backend.app.auth.application import (
    AuthService,
    DirectoryUser,
    SessionState,
    utc_now,
)
from backend.app.quotes.domain import (
    DailyState,
    JournalUnavailable,
    Quote,
    latest_boundary,
    validate_text,
)
from backend.app.shared.api_error import ApiError


class Repository(Protocol):
    def state(self, *, lock: bool = False) -> DailyState: ...
    def quote(self, quote_id: UUID) -> Quote | None: ...
    def page(
        self, author: UUID | None, before: tuple[datetime, int] | None, limit: int
    ) -> list[Quote]: ...
    def create(
        self, author: UUID, creator: UUID, content: str, now: datetime
    ) -> Quote: ...
    def edit(self, quote_id: UUID, content: str, now: datetime) -> Quote: ...
    def select(
        self,
        quote_id: UUID | None,
        now: datetime,
        reason: str,
        boundary: datetime | None,
    ) -> None: ...
    def advance(self, boundary: datetime) -> None: ...
    def latest(
        self, begin: datetime, end: datetime, excluded: list[UUID]
    ) -> UUID | None: ...
    def candidates(self, end: datetime, excluded: list[UUID]) -> list[UUID]: ...
    def delete(self, quotes: list[UUID]) -> int: ...
    def contains_any(self, quotes: list[UUID]) -> bool: ...


class Transaction(Protocol):
    def __call__(
        self, *, snapshot: bool = False
    ) -> AbstractContextManager[Repository]: ...


class JournalRecords(Protocol):
    head: str
    pending: dict[UUID, UUID]
    deleted: set[UUID]

    def require_clean(self) -> None: ...
    def begin(self, quote_id: UUID) -> UUID: ...
    def append(self, phase: str, event_id: UUID, quote_id: UUID) -> None: ...


class DeletionJournal(Protocol):
    def locked(self) -> AbstractContextManager[JournalRecords]: ...


class DailyQuoteSelector:
    def __init__(self, choose: Callable[[list[UUID]], UUID] = choice) -> None:
        self.choose = choose

    def pick(
        self,
        repository: Repository,
        until: datetime,
        previous: UUID | None,
        excluded: list[UUID],
    ) -> tuple[UUID | None, str]:
        latest = repository.latest(until - timedelta(hours=12), until, excluded)
        if latest is not None:
            return latest, "SCHEDULED_LATEST"
        candidates = repository.candidates(until, excluded)
        if not candidates:
            return None, "EMPTY"
        alternatives = [item for item in candidates if item != previous]
        return self.choose(alternatives or candidates), "SCHEDULED_RANDOM"

    def schedule(self, repository: Repository, boundary: datetime) -> None:
        state = repository.state(lock=True)
        if state.last_scheduled_at is not None and state.last_scheduled_at >= boundary:
            return
        if state.selected_at is not None and state.selected_at >= boundary:
            repository.advance(boundary)
            return
        quote, reason = self.pick(repository, boundary, state.quote_id, [])
        repository.select(quote, boundary, reason, boundary)

    def remove(
        self, repository: Repository, state: DailyState, ids: list[UUID], now: datetime
    ) -> int:
        if state.quote_id in ids:
            replacement, _ = self.pick(repository, now, state.quote_id, ids)
            repository.select(replacement, now, "DELETION", None)
        return repository.delete(ids)


@dataclass(frozen=True)
class QuoteView:
    quote: Quote
    author: DirectoryUser
    creator: DirectoryUser
    is_daily: bool


class QuoteService:
    def __init__(
        self,
        auth: AuthService,
        transaction: Transaction,
        journal: DeletionJournal,
        selector: DailyQuoteSelector,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self.auth = auth
        self.transaction = transaction
        self.journal = journal
        self.selector = selector
        self.clock = clock
        self.ready = False

    def is_ready(self) -> bool:
        if not self.ready:
            return False
        try:
            with (
                self.journal.locked() as journal,
                self.transaction(snapshot=True) as repository,
            ):
                journal.require_clean()
                self._verify_archive(repository, journal)
        except Exception:
            return False
        return True

    @contextmanager
    def _guard(self) -> Iterator[JournalRecords]:
        if not self.ready:
            raise JournalUnavailable
        with self.journal.locked() as journal:
            journal.require_clean()
            yield journal

    @contextmanager
    def _store(self, *, snapshot: bool = False) -> Iterator[Repository]:
        with (
            self._guard() as journal,
            self.transaction(snapshot=snapshot) as repository,
        ):
            self._verify_archive(repository, journal)
            yield repository

    @staticmethod
    def _verify_archive(repository: Repository, journal: JournalRecords) -> None:
        if repository.contains_any(list(journal.deleted)):
            raise JournalUnavailable

    def schedule_latest(self) -> None:
        try:
            with self.journal.locked() as journal:
                journal.require_clean()
                with self.transaction() as repository:
                    self._verify_archive(repository, journal)
                    self.selector.schedule(repository, latest_boundary(self.clock()))
        except Exception:
            self.ready = False
            raise
        self.ready = True

    def archive(
        self,
        session: SessionState,
        author: UUID | None,
        before: tuple[datetime, int] | None,
        limit: int,
    ) -> tuple[list[QuoteView], Quote | None]:
        self.auth.require_complete(session)
        if author is not None:
            self._directory([author])
        with self._store(snapshot=True) as repository:
            state = repository.state()
            rows = repository.page(author, before, limit + 1)
        page = rows[:limit]
        return self._views(page, state.quote_id), page[-1] if len(
            rows
        ) > limit else None

    def get(
        self, session: SessionState, quote_id: UUID | None = None
    ) -> QuoteView | None:
        self.auth.require_complete(session)
        with self._store(snapshot=True) as repository:
            state = repository.state()
            if quote_id is None:
                quote_id = state.quote_id
                if quote_id is None:
                    return None
            item = self._quote(repository, quote_id)
        return self._views([item], state.quote_id)[0]

    def create(self, session: SessionState, author: UUID, content: str) -> QuoteView:
        validate_text(content)
        with self._store() as repository:
            repository.state(lock=True)
            self._verify(session)
            directory = self._directory([author, session.account.id])
            now = self.clock()
            item = repository.create(author, session.account.id, content, now)
            repository.select(item.id, now, "NEW_QUOTE", None)
        return QuoteView(
            item, directory[item.author_id], directory[item.creator_id], True
        )

    def edit(self, session: SessionState, quote_id: UUID, content: str) -> QuoteView:
        validate_text(content)
        with self._store() as repository:
            state = repository.state(lock=True)
            self._verify(session)
            item = self._quote(repository, quote_id)
            directory = self._directory([item.author_id, item.creator_id])
            if not item.can_edit(session.account.id):
                raise ApiError("ACCESS_DENIED")
            edited = repository.edit(item.id, content, self.clock())
        return QuoteView(
            edited,
            directory[item.author_id],
            directory[item.creator_id],
            state.quote_id == item.id,
        )

    def delete(self, session: SessionState, quote_id: UUID) -> None:
        with self._guard() as journal:
            event = None
            body_failure = None
            try:
                with self.transaction() as repository:
                    self._verify_archive(repository, journal)
                    state = repository.state(lock=True)
                    self._verify(session)
                    item = self._quote(repository, quote_id)
                    self._directory([item.author_id, item.creator_id])
                    if not item.can_delete(session.account.id):
                        raise ApiError("ACCESS_DENIED")
                    event = journal.begin(quote_id)
                    try:
                        self.selector.remove(
                            repository, state, [quote_id], self.clock()
                        )
                    except Exception as error:
                        body_failure = error
                        raise
            except Exception as error:
                if event is not None:
                    if error is not body_failure:
                        # COMMIT may have reached PostgreSQL. Leave INTENT for operator reconciliation.
                        raise JournalUnavailable from None
                    journal.append("ABORTED", event, quote_id)
                raise
            journal.append("COMMITTED", event, quote_id)

    def _verify(self, session: SessionState) -> None:
        current = self.auth.session_by_hash(session.token_hash)
        if current.account.id != session.account.id:
            raise ApiError("AUTH_REQUIRED")
        self.auth.require_complete(current)

    @staticmethod
    def _quote(repository: Repository, quote_id: UUID) -> Quote:
        quote = repository.quote(quote_id)
        if quote is None:
            raise ApiError("RESOURCE_NOT_FOUND")
        return quote

    def _directory(self, ids: list[UUID]) -> dict[UUID, DirectoryUser]:
        unique = list(dict.fromkeys(ids))
        found = self.auth.directory(unique)
        if len(found) != len(unique):
            raise ApiError("RESOURCE_NOT_FOUND")
        return found

    def _views(self, items: list[Quote], daily: UUID | None) -> list[QuoteView]:
        directory = (
            self._directory(
                [actor for item in items for actor in (item.author_id, item.creator_id)]
            )
            if items
            else {}
        )
        return [
            QuoteView(
                item,
                directory[item.author_id],
                directory[item.creator_id],
                item.id == daily,
            )
            for item in items
        ]
