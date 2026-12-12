from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import Field

from backend.app.auth.presentation import (
    CSRF_HEADER,
    Auth,
    AuthModel,
    AuthRoute,
    CurrentSession,
    UserSummary,
    errors,
    require_csrf,
    settings,
)
from backend.app.quotes.application import QuoteService, QuoteView
from backend.app.quotes.cursor import QuoteCursor
from backend.app.quotes.domain import MOSCOW, JournalUnavailable

router = APIRouter(prefix="/api/v1/quotes", tags=["QUOTES"], route_class=AuthRoute)
Content = Annotated[str, Field(min_length=1, max_length=1000)]
PageSize = Annotated[int, Query(ge=1, le=100)]


def service(request: Request) -> QuoteService:
    result = request.app.state.quotes_service
    if result is None:
        raise JournalUnavailable
    return result


Quotes = Annotated[QuoteService, Depends(service)]


def authorize(request: Request, auth: Auth, session: CurrentSession) -> None:
    require_csrf(request)
    auth.require_complete(session)


MutationAccess = Annotated[None, Depends(authorize)]


class QuoteInput(AuthModel):
    author_id: UUID
    text: Content


class QuotePatch(AuthModel):
    text: Content


class Quote(AuthModel):
    id: UUID
    author_id: UUID
    creator_id: UUID
    author: UserSummary
    creator: UserSummary
    text: Content
    created_at: datetime
    updated_at: datetime | None
    is_daily: bool
    can_edit: bool
    can_delete: bool

    @classmethod
    def from_view(cls, view: QuoteView, actor: UUID) -> "Quote":
        record = view.quote
        return cls(
            id=record.id,
            author_id=record.author_id,
            creator_id=record.creator_id,
            author=UserSummary(
                id=view.author.id,
                display_name=view.author.display_name,
                avatar_key=view.author.avatar_key,
            ),
            creator=UserSummary(
                id=view.creator.id,
                display_name=view.creator.display_name,
                avatar_key=view.creator.avatar_key,
            ),
            text=record.text,
            created_at=record.created_at.astimezone(MOSCOW),
            updated_at=record.updated_at.astimezone(MOSCOW)
            if record.updated_at
            else None,
            is_daily=view.is_daily,
            can_edit=record.can_edit(actor),
            can_delete=record.can_delete(actor),
        )


class Daily(AuthModel):
    quote: Quote | None


class QuotePage(AuthModel):
    items: list[Quote]
    next_cursor: str | None


@router.get("", operation_id="quotes", responses=errors(401, 404))
def quotes(
    request: Request,
    auth: Auth,
    session: CurrentSession,
    service: Quotes,
    author_id: UUID | None = None,
    limit: PageSize = 30,
    cursor: str | None = None,
) -> QuotePage:
    auth.require_complete(session)
    actor = session.account.id
    cursors = QuoteCursor(settings(request).csrf_key, actor, author_id)
    before = cursors.decode(cursor) if cursor is not None else None
    items, last = service.archive(session, author_id, before, limit)
    return QuotePage(
        items=[Quote.from_view(item, actor) for item in items],
        next_cursor=cursors.encode(last) if last is not None else None,
    )


@router.post(
    "",
    status_code=201,
    operation_id="createQuote",
    responses=errors(401, 404),
    openapi_extra=CSRF_HEADER,
)
def create(
    data: QuoteInput, session: CurrentSession, service: Quotes, access: MutationAccess
) -> Quote:
    return Quote.from_view(
        service.create(session, data.author_id, data.text), session.account.id
    )


@router.get("/daily", operation_id="daily", responses=errors(401))
def daily(session: CurrentSession, service: Quotes) -> Daily:
    item = service.get(session)
    return Daily(quote=Quote.from_view(item, session.account.id) if item else None)


@router.get("/{quote_id}", operation_id="quote", responses=errors(401, 404))
def quote(quote_id: UUID, session: CurrentSession, service: Quotes) -> Quote:
    return Quote.from_view(service.get(session, quote_id), session.account.id)


@router.patch(
    "/{quote_id}",
    operation_id="editQuote",
    responses=errors(401, 404),
    openapi_extra=CSRF_HEADER,
)
def edit(
    quote_id: UUID,
    data: QuotePatch,
    session: CurrentSession,
    service: Quotes,
    access: MutationAccess,
) -> Quote:
    return Quote.from_view(
        service.edit(session, quote_id, data.text), session.account.id
    )


@router.delete(
    "/{quote_id}",
    status_code=204,
    operation_id="deleteQuote",
    responses=errors(401, 404),
    openapi_extra=CSRF_HEADER,
)
def delete(
    quote_id: UUID, session: CurrentSession, service: Quotes, access: MutationAccess
) -> Response:
    service.delete(session, quote_id)
    return Response(status_code=204)
