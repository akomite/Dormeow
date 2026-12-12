import logging
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import asdict, dataclass
from functools import partial
from hashlib import sha256
from json import dumps
from typing import ClassVar, Protocol
from uuid import UUID

from anyio.to_thread import run_sync

from backend.app.auth.application import AuthService, DirectoryUser, SessionState
from backend.app.finance.cursors import Cursors
from backend.app.finance.domain import (
    Direction,
    Operation,
    Pair,
    Receipt,
    canonical_pair,
    settlement_amount,
)
from backend.app.finance.queue import PairQueue
from backend.app.shared.api_error import ApiError

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Debt:
    kind: ClassVar[str] = "DEBT_CREATE"
    counterparty_id: UUID
    direction: Direction
    amount: int
    reason: str | None


@dataclass(frozen=True)
class Settle:
    kind: ClassVar[str] = "SETTLE"
    pair_id: UUID
    expected_version: str
    expected_balance: str


@dataclass(frozen=True)
class Cancel:
    kind: ClassVar[str] = "CANCEL"
    operation_id: UUID


Command = Debt | Settle | Cancel


@dataclass(frozen=True)
class PairView:
    pair: Pair
    balance: int
    counterparty: DirectoryUser


class Repository(Protocol):
    def pair(
        self, pair_id: UUID, actor: UUID, *, lock: bool = False
    ) -> Pair | None: ...
    def create_pair(self, members: tuple[UUID, UUID]) -> Pair: ...
    def pair_for_operation(self, operation_id: UUID, actor: UUID) -> Pair | None: ...
    def pair_page(
        self, actor: UUID, after: UUID | None, limit: int
    ) -> list[tuple[Pair, int]]: ...
    def balance(self, pair_id: UUID) -> int: ...
    def latest_settlement(self, pair_id: UUID) -> UUID | None: ...
    def operation(self, pair_id: UUID, operation_id: UUID) -> Operation | None: ...
    def operation_page(
        self, pair_id: UUID, before: int | None, limit: int
    ) -> list[Operation]: ...
    def insert_operation(
        self,
        pair_id: UUID,
        sequence: int,
        actor: UUID,
        amount: int,
        operation_type: str,
        reason: str | None = None,
    ) -> UUID: ...
    def link_active_debts(self, pair_id: UUID, settlement_id: UUID) -> None: ...
    def cancel(self, operation_id: UUID, actor: UUID) -> None: ...
    def save_receipt(
        self, actor: UUID, kind: str, key: UUID, request_hash: str, receipt: Receipt
    ) -> None: ...
    def receipt(
        self, actor: UUID, kind: str, key: UUID
    ) -> tuple[str, Receipt] | None: ...


class Transaction(Protocol):
    def __call__(
        self, *, snapshot: bool = False
    ) -> AbstractContextManager[Repository]: ...


class FinanceService:
    def __init__(
        self,
        auth: AuthService,
        transaction: Transaction,
        queue: PairQueue,
        publish: Callable[[UUID, int], None] | None = None,
    ) -> None:
        self.auth = auth
        self.transaction = transaction
        self.queue = queue
        self.publish = publish

    def pair_page(
        self,
        session: SessionState,
        after: UUID | None,
        limit: int,
    ) -> tuple[list[PairView], UUID | None]:
        self.auth.require_complete(session)
        actor = session.account.id
        with self.transaction(snapshot=True) as repository:
            rows = repository.pair_page(actor, after, limit + 1)
        page = rows[:limit]
        ids = [pair.counterparty(actor) for pair, _ in page]
        directory = self.auth.directory(ids) if ids else {}
        items = [
            PairView(pair, pair.relative(actor, balance), directory[other])
            for (pair, balance), other in zip(page, ids, strict=True)
            if other in directory
        ]
        return items, page[-1][0].id if len(rows) > limit else None

    def pair(self, session: SessionState, pair_id: UUID) -> PairView:
        self.auth.require_complete(session)
        actor = session.account.id
        with self.transaction(snapshot=True) as repository:
            pair = self._own_pair(repository, pair_id, actor)
            balance = repository.balance(pair.id)
        return self._view(pair, actor, balance)

    def operations(
        self,
        session: SessionState,
        pair_id: UUID,
        token: str | None,
        cursors: Cursors,
        limit: int,
    ) -> tuple[PairView, list[Operation], UUID | None, int | None]:
        self.auth.require_complete(session)
        actor = session.account.id
        with self.transaction(snapshot=True) as repository:
            pair = self._own_pair(repository, pair_id, actor)
            before = None
            if token is not None:
                position, cursor_version = cursors.decode(token, actor, pair_id)
                if cursor_version != pair.version:
                    raise ApiError("CURSOR_STALE")
                before = int(position)
            balance = repository.balance(pair.id)
            latest = repository.latest_settlement(pair.id)
            rows = repository.operation_page(pair.id, before, limit + 1)
        items = rows[:limit]
        position = items[-1].sequence_no if len(rows) > limit else None
        return self._view(pair, actor, balance), items, latest, position

    async def mutate(
        self, session: SessionState, command: Command, key: UUID
    ) -> Receipt:
        members, pair_id, initiator = await run_sync(self._prepare, session, command)
        return await self.queue.submit(
            members,
            initiator.display_name,
            initiator.login,
            partial(self._mutate, session, command, key, members, pair_id),
        )

    def _prepare(
        self, session: SessionState, command: Command
    ) -> tuple[tuple[UUID, UUID], UUID | None, DirectoryUser]:
        self.auth.require_complete(session)
        actor = session.account.id
        if isinstance(command, Debt):
            members = canonical_pair(actor, command.counterparty_id)
            pair_id = None
        else:
            with self.transaction() as repository:
                if isinstance(command, Settle):
                    pair = self._own_pair(repository, command.pair_id, actor)
                else:
                    pair = repository.pair_for_operation(command.operation_id, actor)
                    if pair is None:
                        raise ApiError("RESOURCE_NOT_FOUND")
            members, pair_id = pair.members, pair.id
        return members, pair_id, self._members(members)[actor]

    def _mutate(
        self,
        session: SessionState,
        command: Command,
        key: UUID,
        members: tuple[UUID, UUID],
        pair_id: UUID | None,
    ) -> Receipt:
        actor = session.account.id
        request_hash = sha256(
            dumps(asdict(command), default=str, sort_keys=True).encode()
        ).hexdigest()
        with self.transaction() as repository:
            pair = (
                self._own_pair(repository, pair_id, actor, lock=True)
                if pair_id
                else repository.create_pair(members)
            )
            current_session = self.auth.session_by_hash(session.token_hash)
            self.auth.require_complete(current_session)
            if current_session.account.id != actor:
                raise ApiError("AUTH_REQUIRED")
            self._members(pair.members)

            operation = None
            if isinstance(command, Cancel):
                operation = repository.operation(pair.id, command.operation_id)
                if operation is None:
                    raise ApiError("RESOURCE_NOT_FOUND")
                if operation.operation_type == "DEBT" and operation.creator_id != actor:
                    raise ApiError("ACCESS_DENIED")

            replay = repository.receipt(actor, command.kind, key)
            if replay is not None:
                saved_hash, receipt = replay
                if saved_hash != request_hash or receipt.pair_id != pair.id:
                    raise ApiError("IDEMPOTENCY_CONFLICT")
                return receipt

            version = pair.next_version()
            if isinstance(command, Debt):
                amount = pair.relative(
                    actor,
                    -command.amount if command.direction == "I_OWE" else command.amount,
                )
                operation_id = repository.insert_operation(
                    pair.id, version, actor, amount, "DEBT", command.reason
                )
            elif isinstance(command, Settle):
                amount = settlement_amount(
                    pair,
                    actor,
                    repository.balance(pair.id),
                    command.expected_version,
                    command.expected_balance,
                )
                operation_id = repository.insert_operation(
                    pair.id, version, actor, amount, "SETTLEMENT"
                )
                repository.link_active_debts(pair.id, operation_id)
            else:
                if operation is None or not operation.can_cancel(
                    actor, repository.latest_settlement(pair.id)
                ):
                    raise ApiError("OPERATION_NOT_CANCELLABLE")
                operation_id = operation.id
                repository.cancel(operation_id, actor)

            receipt = Receipt(operation_id, pair.id, version)
            repository.save_receipt(actor, command.kind, key, request_hash, receipt)
        if self.publish is not None:
            try:
                self.publish(receipt.pair_id, receipt.version)
            except Exception:
                logger.error("Finance post-commit publication failed")
        return receipt

    def _members(self, members: tuple[UUID, UUID]) -> dict[UUID, DirectoryUser]:
        directory = self.auth.directory(list(members))
        if len(directory) != 2:
            raise ApiError("RESOURCE_NOT_FOUND")
        return directory

    def _view(self, pair: Pair, actor: UUID, balance: int) -> PairView:
        directory = self._members(pair.members)
        return PairView(
            pair, pair.relative(actor, balance), directory[pair.counterparty(actor)]
        )

    @staticmethod
    def _own_pair(
        repository: Repository, pair_id: UUID, actor: UUID, *, lock: bool = False
    ) -> Pair:
        pair = repository.pair(pair_id, actor, lock=lock)
        if pair is None:
            raise ApiError("RESOURCE_NOT_FOUND")
        return pair
