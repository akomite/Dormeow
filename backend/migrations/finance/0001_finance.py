"""Create FINANCE storage."""

import sqlalchemy as sa
from alembic import op

revision = "0001_finance"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "financial_pairs",
        sa.Column("id", sa.Uuid(), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("user_a_id", sa.Uuid(), nullable=False),
        sa.Column("user_b_id", sa.Uuid(), nullable=False),
        sa.Column("version", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("user_a_id < user_b_id", name="ck_financial_pairs_order"),
        sa.CheckConstraint("version >= 0", name="ck_financial_pairs_version"),
        sa.UniqueConstraint("user_a_id", "user_b_id", name="uq_financial_pairs_users"),
    )
    op.create_index("ix_financial_pairs_user_b_id", "financial_pairs", ["user_b_id"])

    op.create_table(
        "financial_operations",
        sa.Column("id", sa.Uuid(), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column(
            "pair_id", sa.Uuid(), sa.ForeignKey("financial_pairs.id", ondelete="RESTRICT"), nullable=False
        ),
        sa.Column("sequence_no", sa.BigInteger(), nullable=False),
        sa.Column("operation_type", sa.String(16), nullable=False),
        sa.Column("creator_id", sa.Uuid(), nullable=False),
        sa.Column("signed_amount", sa.BigInteger(), nullable=False),
        sa.Column("reason", sa.String(255)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("cancelled_at", sa.DateTime(timezone=True)),
        sa.Column("cancelled_by", sa.Uuid()),
        sa.UniqueConstraint("pair_id", "sequence_no", name="uq_financial_operations_pair_sequence"),
        sa.CheckConstraint("sequence_no > 0", name="ck_financial_operations_sequence"),
        sa.CheckConstraint("operation_type IN ('DEBT', 'SETTLEMENT')", name="ck_financial_operations_type"),
        sa.CheckConstraint(
            "signed_amount <> 0 AND "
            "(operation_type <> 'DEBT' OR signed_amount BETWEEN -100000 AND 100000)",
            name="ck_financial_operations_amount",
        ),
        sa.CheckConstraint("operation_type = 'DEBT' OR reason IS NULL", name="ck_financial_operations_reason"),
        sa.CheckConstraint(
            "(cancelled_at IS NULL AND cancelled_by IS NULL) OR "
            "(cancelled_at IS NOT NULL AND cancelled_at >= created_at AND cancelled_by IS NOT NULL)",
            name="ck_financial_operations_cancellation",
        ),
    )
    op.create_index(
        "ix_financial_operations_active_settlements",
        "financial_operations",
        ["pair_id", sa.text("sequence_no DESC")],
        postgresql_where=sa.text("operation_type = 'SETTLEMENT' AND cancelled_at IS NULL"),
    )

    op.create_table(
        "settlement_items",
        sa.Column(
            "settlement_id", sa.Uuid(),
            sa.ForeignKey("financial_operations.id", ondelete="RESTRICT"), primary_key=True,
        ),
        sa.Column(
            "debt_id", sa.Uuid(),
            sa.ForeignKey("financial_operations.id", ondelete="RESTRICT"), primary_key=True,
        ),
        sa.CheckConstraint("settlement_id <> debt_id", name="ck_settlement_items_distinct"),
    )
    op.create_index("ix_settlement_items_debt_id", "settlement_items", ["debt_id"])

    op.create_table(
        "idempotency_keys",
        sa.Column("id", sa.Uuid(), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("initiator_id", sa.Uuid(), nullable=False),
        sa.Column("command_type", sa.String(32), nullable=False),
        sa.Column("request_key", sa.Uuid(), nullable=False),
        sa.Column("request_hash", sa.Text(), nullable=False),
        sa.Column(
            "operation_id", sa.Uuid(),
            sa.ForeignKey("financial_operations.id", ondelete="RESTRICT"), nullable=False,
        ),
        sa.Column("result_version", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint(
            "initiator_id", "command_type", "request_key", name="uq_idempotency_keys_request"
        ),
        sa.CheckConstraint(
            "command_type IN ('DEBT_CREATE', 'SETTLE', 'CANCEL')", name="ck_idempotency_keys_command"
        ),
    )
    op.create_index("ix_idempotency_keys_operation_id", "idempotency_keys", ["operation_id"])

    op.execute("GRANT SELECT, INSERT, UPDATE ON financial_pairs, financial_operations TO dormeow_finance_app")
    op.execute("GRANT SELECT, INSERT ON settlement_items, idempotency_keys TO dormeow_finance_app")


def downgrade() -> None:
    op.drop_table("idempotency_keys")
    op.drop_table("settlement_items")
    op.drop_table("financial_operations")
    op.drop_table("financial_pairs")
