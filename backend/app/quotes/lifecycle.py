import logging
from os import environ
from pathlib import Path

from anyio.to_thread import run_sync
from fastapi import FastAPI

from backend.app.auth.infrastructure import get_auth_service
from backend.app.quotes.application import DailyQuoteSelector, QuoteService
from backend.app.quotes.domain import MOSCOW
from backend.app.quotes.infrastructure import quotes_transaction
from backend.app.quotes.journal import Journal

logger = logging.getLogger(__name__)


def deletion_journal() -> Journal:
    return Journal(
        Path(environ.get("QUOTES_JOURNAL_DIR", "/var/lib/dormeow/quote-journal"))
    )


def run_selection(service: QuoteService) -> None:
    try:
        service.schedule_latest()
    except Exception:
        logger.error("QUOTES selection or journal verification failed")


def retry_selection(service: QuoteService) -> None:
    if not service.ready:
        run_selection(service)


async def start_quotes(app: FastAPI) -> None:
    app.state.quotes_service = None
    if not environ.get("QUOTES_DB_PASSWORD"):
        return
    auth = await run_sync(get_auth_service)
    service = QuoteService(
        auth, quotes_transaction, deletion_journal(), DailyQuoteSelector()
    )
    app.state.quotes_service = service
    await run_sync(run_selection, service)
    scheduler = app.state.scheduler
    scheduler.add_job(
        run_selection,
        "cron",
        hour="0,12",
        minute=0,
        timezone=MOSCOW,
        args=[service],
        coalesce=True,
        misfire_grace_time=None,
        id="daily-quotes",
    )
    scheduler.add_job(
        retry_selection,
        "interval",
        minutes=1,
        args=[service],
        id="retry-daily-quotes",
    )
