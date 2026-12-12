from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import Mock
from uuid import uuid4

import pytest

from backend.app.quotes.application import DailyQuoteSelector
from backend.app.quotes.cursor import QuoteCursor
from backend.app.quotes.domain import (
    DailyState,
    JournalUnavailable,
    Quote,
    latest_boundary,
    validate_text,
)
from backend.app.quotes.journal import Journal
from backend.app.shared.api_error import ApiError


@pytest.mark.parametrize("length", [1, 1000])
def test_valid_text_boundaries(length: int) -> None:
    validate_text("я" * length)


@pytest.mark.parametrize("content", ["", "A" * 1001, " \u00a0\t", "abc\0"])
def test_invalid_text(content: str) -> None:
    with pytest.raises(ApiError, match="VALIDATION_ERROR"):
        validate_text(content)


@pytest.mark.parametrize(
    ("hour", "minute", "expected"),
    [(8, 59, "00:00"), (9, 0, "12:00"), (20, 59, "12:00"), (21, 0, "00:00")],
)
def test_moscow_boundaries(hour, minute, expected) -> None:
    boundary = latest_boundary(datetime(2026, 12, 12, hour, minute, tzinfo=UTC))
    assert boundary.strftime("%H:%M") == expected
    assert boundary.utcoffset() == timedelta(hours=3)


def test_latest_then_random_excluding_previous_and_empty() -> None:
    current, alternate = uuid4(), uuid4()
    now = datetime.now(UTC)
    repo = Mock()
    chooser = Mock(side_effect=lambda candidates: candidates[0])
    selector = DailyQuoteSelector(chooser)
    repo.latest.return_value = current
    assert selector.pick(repo, now, current, []) == (current, "SCHEDULED_LATEST")
    repo.latest.assert_called_once_with(now - timedelta(hours=12), now, [])
    chooser.assert_not_called()
    repo.latest.return_value = None
    repo.candidates.return_value = [current, alternate]
    assert selector.pick(repo, now, current, []) == (alternate, "SCHEDULED_RANDOM")
    repo.candidates.return_value = [current]
    assert selector.pick(repo, now, current, []) == (current, "SCHEDULED_RANDOM")
    repo.candidates.return_value = []
    assert selector.pick(repo, now, current, []) == (None, "EMPTY")


def test_schedule_preserves_later_selection_and_repeated_boundary() -> None:
    boundary = latest_boundary(datetime.now(UTC))
    repo = Mock()
    repo.state.return_value = DailyState(uuid4(), boundary + timedelta(minutes=1), None)
    selector = DailyQuoteSelector()
    selector.schedule(repo, boundary)
    repo.advance.assert_called_once_with(boundary)
    repo.select.assert_not_called()
    repo.state.return_value = DailyState(uuid4(), boundary, boundary)
    selector.schedule(repo, boundary)
    assert repo.advance.call_count == 1


def test_signed_cursor_preserves_bigint_and_scope() -> None:
    actor, author = uuid4(), uuid4()
    quote = Quote(
        uuid4(), author, actor, "synthetic", 2**63 - 1, datetime.now(UTC), None
    )
    codec = QuoteCursor(b"fixture", actor, author)
    cursor = codec.encode(quote)
    assert codec.decode(cursor) == (quote.created_at, quote.sequence_no)
    for wrong, value in (
        (codec, "!" + cursor),
        (QuoteCursor(b"fixture", uuid4(), author), cursor),
        (QuoteCursor(b"fixture", actor, None), cursor),
    ):
        with pytest.raises(ApiError, match="VALIDATION_ERROR"):
            wrong.decode(value)


def test_journal_pending_phases_and_truncated_tail_refused(tmp_path: Path) -> None:
    journal = Journal(tmp_path)
    with pytest.raises(JournalUnavailable):
        with journal.locked():
            pytest.fail("missing journal accepted")
    journal.initialize()
    first, second = uuid4(), uuid4()
    with journal.locked() as log:
        interrupted = log.begin(first)
    with journal.locked() as log:
        with pytest.raises(JournalUnavailable):
            log.require_clean()
        log.append("ABORTED", interrupted, first)
        event = log.begin(second)
        log.append("COMMITTED", event, second)
    with journal.locked() as log:
        log.require_clean()
        assert log.deleted == {second}
    data = journal.log_path.read_bytes().splitlines(keepends=True)
    journal.log_path.write_bytes(b"".join(data[:-1]))
    with pytest.raises(JournalUnavailable):
        with journal.locked():
            pytest.fail("complete suffix truncation accepted")


def test_journal_refuses_corruption_and_missing_head(tmp_path: Path) -> None:
    journal = Journal(tmp_path)
    journal.initialize()
    quote = uuid4()
    with journal.locked() as log:
        event = log.begin(quote)
        log.append("COMMITTED", event, quote)
    original = journal.log_path.read_bytes()
    journal.log_path.write_bytes(original.replace(b"COMMITTED", b"ABORTED"))
    with pytest.raises(JournalUnavailable):
        with journal.locked():
            pytest.fail("modified journal accepted")
    journal.log_path.write_bytes(original)
    journal.head_path.unlink()
    with pytest.raises(JournalUnavailable):
        with journal.locked():
            pytest.fail("missing head accepted")


def test_failure_syncing_final_head_leaves_the_journal_closed(
    tmp_path: Path, monkeypatch
) -> None:
    journal = Journal(tmp_path)
    journal.initialize()
    quote = uuid4()
    with journal.locked() as log:
        event = log.begin(quote)

        def unavailable(_: str) -> None:
            raise OSError("synthetic write failure")

        monkeypatch.setattr(journal, "_write_head", unavailable)
        with pytest.raises(JournalUnavailable):
            log.append("COMMITTED", event, quote)
    with pytest.raises(JournalUnavailable):
        with journal.locked():
            pytest.fail("unsynchronized terminal record was accepted")
