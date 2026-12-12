from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request
from pydantic import Field

from backend.app.auth.presentation import (
    CSRF_HEADER,
    MOSCOW,
    Auth,
    AuthModel,
    AuthRoute,
    CurrentSession,
    UserSummary,
    errors,
    require_csrf,
    settings,
)
from backend.app.auth.rate_limit import Limit
from backend.app.finance.application import (
    Cancel,
    Debt,
    FinanceService,
    PairView,
    Settle,
)
from backend.app.finance.cursors import Cursors
from backend.app.finance.domain import Direction, OperationType, Receipt
from backend.app.finance.domain import Operation as StoredOperation
from backend.app.finance.infrastructure import finance_transaction
from backend.app.finance.queue import PairQueue
from backend.app.shared.api_error import ApiError

Natural = Annotated[str, Field(pattern=r"^(0|[1-9][0-9]*)$")]
Signed = Annotated[str, Field(pattern=r"^(0|-?[1-9][0-9]*)$")]
PageSize = Annotated[int, Query(ge=1, le=100)]
IdempotencyKey = Annotated[UUID, Header(alias="Idempotency-Key")]

queue = PairQueue()
router = APIRouter(prefix="/api/v1/finance", tags=["FINANCE"], route_class=AuthRoute)


def finance_service(request: Request, auth: Auth) -> FinanceService:
    return FinanceService(
        auth, finance_transaction, queue, request.app.state.finance_connections.publish
    )


Finance = Annotated[FinanceService, Depends(finance_service)]


class DebtInput(AuthModel):
    counterparty_id: UUID
    direction: Direction
    amount: Annotated[int, Field(strict=True, ge=1, le=100000)]
    reason: Annotated[str, Field(max_length=255)] | None = None


class SettlementInput(AuthModel):
    expected_version: Natural
    expected_balance: Signed


class Pair(AuthModel):
    id: UUID
    counterparty: UserSummary
    balance: Signed
    version: Natural

    @classmethod
    def from_view(cls, view: PairView) -> "Pair":
        other = view.counterparty
        return cls(
            id=view.pair.id,
            balance=str(view.balance),
            version=str(view.pair.version),
            counterparty=UserSummary(
                id=other.id,
                display_name=other.display_name,
                avatar_key=other.avatar_key,
            ),
        )


class Operation(AuthModel):
    id: UUID
    pair_id: UUID
    sequence_no: Natural
    operation_type: OperationType
    creator_id: UUID
    debtor_id: UUID
    creditor_id: UUID
    amount: Natural
    reason: str | None
    created_at: datetime
    status: Literal["ACTIVE", "SETTLED"]
    can_cancel: bool

    @classmethod
    def from_history(
        cls,
        record: StoredOperation,
        view: PairView,
        actor: UUID,
        latest: UUID | None,
    ) -> "Operation":
        debtor, creditor = record.parties(view.pair)
        return cls(
            id=record.id,
            pair_id=record.pair_id,
            sequence_no=str(record.sequence_no),
            operation_type=record.operation_type,
            creator_id=record.creator_id,
            debtor_id=debtor,
            creditor_id=creditor,
            amount=str(abs(record.signed_amount)),
            reason=record.reason,
            created_at=record.created_at.astimezone(MOSCOW),
            status="SETTLED" if record.settled else "ACTIVE",
            can_cancel=record.can_cancel(actor, latest),
        )


class MutationReceipt(AuthModel):
    operation_id: UUID
    pair_id: UUID
    version: Natural

    @classmethod
    def from_receipt(cls, receipt: Receipt) -> "MutationReceipt":
        return cls(
            operation_id=receipt.operation_id,
            pair_id=receipt.pair_id,
            version=str(receipt.version),
        )


class PairPage(AuthModel):
    items: list[Pair]
    next_cursor: str | None


class OperationPage(AuthModel):
    items: list[Operation]
    next_cursor: str | None
    pair: Pair


def authorize_mutation(request: Request, auth: Auth, session: CurrentSession) -> None:
    require_csrf(request)
    auth.require_complete(session)
    if len(request.headers.getlist("idempotency-key")) > 1:
        raise ApiError("VALIDATION_ERROR", field_name="Idempotency-Key")
    request.app.state.auth_limits.consume(
        Limit("finance-mutation", str(session.account.id), 30, 60)
    )


MutationAccess = Annotated[None, Depends(authorize_mutation)]


@router.get("/pairs", operation_id="pairs", responses=errors(401))
def pairs(
    request: Request,
    auth: Auth,
    session: CurrentSession,
    service: Finance,
    limit: PageSize = 30,
    cursor: str | None = None,
) -> PairPage:
    auth.require_complete(session)
    actor = session.account.id
    cursors = Cursors(settings(request).csrf_key)
    after = UUID(cursors.decode(cursor, actor, None)[0]) if cursor is not None else None
    views, position = service.pair_page(session, after, limit)
    return PairPage(
        items=[Pair.from_view(view) for view in views],
        next_cursor=cursors.encode(actor, None, str(position), None)
        if position
        else None,
    )


@router.get("/pairs/{pair_id}", operation_id="pair", responses=errors(401, 404))
def pair(pair_id: UUID, session: CurrentSession, service: Finance) -> Pair:
    return Pair.from_view(service.pair(session, pair_id))


@router.get(
    "/pairs/{pair_id}/operations",
    operation_id="operations",
    responses=errors(401, 404, 409),
)
def operations(
    request: Request,
    pair_id: UUID,
    session: CurrentSession,
    service: Finance,
    limit: PageSize = 30,
    cursor: str | None = None,
) -> OperationPage:
    actor = session.account.id
    cursors = Cursors(settings(request).csrf_key)
    view, rows, latest, position = service.operations(
        session, pair_id, cursor, cursors, limit
    )
    return OperationPage(
        items=[Operation.from_history(row, view, actor, latest) for row in rows],
        pair=Pair.from_view(view),
        next_cursor=cursors.encode(actor, pair_id, str(position), view.pair.version)
        if position
        else None,
    )


@router.post(
    "/debts",
    status_code=201,
    operation_id="debt",
    responses=errors(401, 404, 409),
    openapi_extra=CSRF_HEADER,
)
async def debt(
    data: DebtInput,
    key: IdempotencyKey,
    session: CurrentSession,
    service: Finance,
    access: MutationAccess,
) -> MutationReceipt:
    if data.reason and (not data.reason.strip() or "\x00" in data.reason):
        raise ApiError("VALIDATION_ERROR", field_name="reason")
    command = Debt(
        data.counterparty_id, data.direction, data.amount, data.reason or None
    )
    return MutationReceipt.from_receipt(await service.mutate(session, command, key))


@router.post(
    "/pairs/{pair_id}/settlements",
    status_code=201,
    operation_id="settle",
    responses=errors(401, 404, 409),
    openapi_extra=CSRF_HEADER,
)
async def settle(
    pair_id: UUID,
    data: SettlementInput,
    key: IdempotencyKey,
    session: CurrentSession,
    service: Finance,
    access: MutationAccess,
) -> MutationReceipt:
    command = Settle(pair_id, data.expected_version, data.expected_balance)
    return MutationReceipt.from_receipt(await service.mutate(session, command, key))


@router.post(
    "/operations/{operation_id}/cancel",
    operation_id="cancel",
    responses=errors(401, 404, 409),
    openapi_extra=CSRF_HEADER,
)
async def cancel(
    operation_id: UUID,
    key: IdempotencyKey,
    session: CurrentSession,
    service: Finance,
    access: MutationAccess,
) -> MutationReceipt:
    return MutationReceipt.from_receipt(
        await service.mutate(session, Cancel(operation_id), key)
    )
