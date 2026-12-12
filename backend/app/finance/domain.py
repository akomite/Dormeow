from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import UUID

from backend.app.shared.api_error import ApiError

Direction = Literal["I_OWE", "OWED_TO_ME"]
OperationType = Literal["DEBT", "SETTLEMENT"]
BIGINT_MIN = -(2**63)
BIGINT_MAX = 2**63 - 1


def canonical_pair(actor: UUID, other: UUID) -> tuple[UUID, UUID]:
    if actor == other:
        raise ApiError("VALIDATION_ERROR", field_name="counterparty_id")
    return (actor, other) if actor < other else (other, actor)


@dataclass(frozen=True)
class Pair:
    id: UUID
    user_a_id: UUID
    user_b_id: UUID
    version: int

    @property
    def members(self) -> tuple[UUID, UUID]:
        return self.user_a_id, self.user_b_id

    def counterparty(self, actor: UUID) -> UUID:
        if actor == self.user_a_id:
            return self.user_b_id
        if actor == self.user_b_id:
            return self.user_a_id
        raise ApiError("RESOURCE_NOT_FOUND")

    def relative(self, actor: UUID, signed_amount: int) -> int:
        return (
            signed_amount
            if self.counterparty(actor) == self.user_b_id
            else -signed_amount
        )

    def next_version(self) -> int:
        version = self.version + 1
        if version > BIGINT_MAX:
            raise ApiError("INTERNAL_ERROR")
        return version


@dataclass(frozen=True)
class Operation:
    id: UUID
    pair_id: UUID
    sequence_no: int
    operation_type: OperationType
    creator_id: UUID
    signed_amount: int
    reason: str | None
    created_at: datetime
    cancelled_at: datetime | None
    settled: bool

    def parties(self, pair: Pair) -> tuple[UUID, UUID]:
        if (self.signed_amount > 0) == (self.operation_type == "DEBT"):
            return pair.user_b_id, pair.user_a_id
        return pair.user_a_id, pair.user_b_id

    def can_cancel(self, actor: UUID, latest_settlement: UUID | None) -> bool:
        if self.cancelled_at is not None:
            return False
        if self.operation_type == "DEBT":
            return self.creator_id == actor and not self.settled
        return self.id == latest_settlement


@dataclass(frozen=True)
class Receipt:
    operation_id: UUID
    pair_id: UUID
    version: int


def settlement_amount(
    pair: Pair, actor: UUID, signed_balance: int, version: str, balance: str
) -> int:
    relative_balance = pair.relative(actor, signed_balance)
    if version != str(pair.version) or balance != str(relative_balance):
        raise ApiError(
            "FINANCE_STATE_CHANGED",
            details={
                "current_version": str(pair.version),
                "current_balance": str(relative_balance),
            },
        )
    if not signed_balance:
        raise ApiError("ZERO_BALANCE")
    if not BIGINT_MIN <= -signed_balance <= BIGINT_MAX:
        raise ApiError("VALIDATION_ERROR", field_name="expected_balance")
    return -signed_balance
