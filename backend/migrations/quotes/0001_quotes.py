"""Create QUOTES storage and seed its daily selection row."""

import sqlalchemy as sa
from alembic import op

revision = "0001_quotes"
down_revision = None
branch_labels = None
depends_on = None

DAILY_STATE_ID = "00000000-0000-4000-8000-000000000001"


def upgrade() -> None:
    op.create_table(
        "quotes",
        sa.Column("id", sa.Uuid(), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("author_id", sa.Uuid(), nullable=False),
        sa.Column("creator_id", sa.Uuid(), nullable=False),
        sa.Column("text", sa.String(1000), nullable=False),
        sa.Column("sequence_no", sa.BigInteger(), sa.Identity(), nullable=False, unique=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("text ~ '[^[:space:]]'", name="ck_quotes_text"),
        sa.CheckConstraint("sequence_no > 0", name="ck_quotes_sequence"),
        sa.CheckConstraint("updated_at >= created_at", name="ck_quotes_updated_at"),
    )
    chronology = [sa.text("created_at DESC"), sa.text("sequence_no DESC")]
    op.create_index("ix_quotes_author_chronology", "quotes", ["author_id", *chronology])
    op.create_index("ix_quotes_chronology", "quotes", chronology)

    op.create_table(
        "daily_quote_state",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("quote_id", sa.Uuid(), sa.ForeignKey("quotes.id", ondelete="RESTRICT")),
        sa.Column("selected_at", sa.DateTime(timezone=True)),
        sa.Column("last_scheduled_at", sa.DateTime(timezone=True)),
        sa.Column("selection_reason", sa.String(32), nullable=False),
        sa.CheckConstraint(f"id = '{DAILY_STATE_ID}'", name="ck_daily_quote_state_id"),
        sa.CheckConstraint(
            "(selection_reason = 'EMPTY' AND quote_id IS NULL AND selected_at IS NULL) OR "
            "(selection_reason IN ('NEW_QUOTE', 'SCHEDULED_LATEST', 'SCHEDULED_RANDOM', 'DELETION') "
            "AND quote_id IS NOT NULL AND selected_at IS NOT NULL)",
            name="ck_daily_quote_state_selection",
        ),
        sa.CheckConstraint(
            "(last_scheduled_at AT TIME ZONE 'Europe/Moscow')::time IN (TIME '00:00', TIME '12:00')",
            name="ck_daily_quote_state_schedule",
        ),
    )
    op.execute(f"INSERT INTO daily_quote_state (id, selection_reason) VALUES ('{DAILY_STATE_ID}', 'EMPTY')")
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON quotes TO dormeow_quotes_app")
    op.execute("GRANT SELECT ON daily_quote_state TO dormeow_quotes_app")
    op.execute(
        "GRANT UPDATE (quote_id, selected_at, last_scheduled_at, selection_reason) "
        "ON daily_quote_state TO dormeow_quotes_app"
    )


def downgrade() -> None:
    op.drop_table("daily_quote_state")
    op.drop_table("quotes")
