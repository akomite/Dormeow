FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016 AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app

COPY backend/requirements.lock backend/requirements.lock
RUN python -m pip install --no-cache-dir -r backend/requirements.lock \
    && python -m pip check

RUN useradd --system --uid 10001 dormeow
RUN install -d -o dormeow -m 0700 /var/lib/dormeow/quote-journal \
    && touch /var/lib/dormeow/quote-journal/.volume
COPY backend/__init__.py backend/__init__.py
COPY backend/app backend/app
COPY backend/migrations backend/migrations
COPY alembic.ini alembic.ini

USER dormeow
EXPOSE 8000
CMD ["python", "-m", "uvicorn", "backend.app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--no-access-log", "--no-proxy-headers", "--ws", "websockets", "--ws-ping-interval", "20", "--ws-ping-timeout", "20"]

FROM runtime AS coverage
USER root
COPY backend/coverage.ini backend/coverage.ini
RUN python -m pip install --no-cache-dir coverage==7.12.0 \
    && install -d -o dormeow -m 0700 /coverage \
    && touch /coverage/.volume \
    && printf '%s\n' 'import coverage; coverage.process_startup()' \
        > /usr/local/lib/python3.12/site-packages/dormeow_coverage.pth
USER dormeow

FROM runtime AS production
