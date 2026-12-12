from dataclasses import dataclass
from datetime import datetime
from uuid import UUID
from zoneinfo import ZoneInfo

from backend.app.shared.api_error import ApiError

MOSCOW = ZoneInfo("Europe/Moscow")
STATE_ID = UUID("00000000-0000-4000-8000-000000000001")


class JournalUnavailable(ApiError):
    def __init__(self) -> None:
        super().__init__("SERVICE_UNAVAILABLE")


def latest_boundary(now: datetime) -> datetime:
    local = now.astimezone(MOSCOW)
    return local.replace(
        hour=0 if local.hour < 12 else 12, minute=0, second=0, microsecond=0
    )


def validate_text(text: str) -> None:
    if not 1 <= len(text) <= 1000 or not text.strip() or "\x00" in text:
        raise ApiError("VALIDATION_ERROR", field_name="text")


@dataclass(frozen=True)
class Quote:
    id: UUID
    author_id: UUID
    creator_id: UUID
    text: str
    sequence_no: int
    created_at: datetime
    updated_at: datetime | None

    def can_edit(self, actor: UUID) -> bool:
        return self.creator_id == actor

    def can_delete(self, actor: UUID) -> bool:
        return actor in (self.author_id, self.creator_id)


@dataclass(frozen=True)
class DailyState:
    quote_id: UUID | None
    selected_at: datetime | None
    last_scheduled_at: datetime | None
