"""Create AUTH storage."""

import sqlalchemy as sa
from alembic import op

revision = "0001_auth"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.Uuid(), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("login", sa.String(127), nullable=False, unique=True),
        sa.Column("password_hash", sa.Text(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="PENDING"),
        sa.Column("role", sa.String(16), nullable=False, server_default="USER"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("approved_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint(
            "login COLLATE \"C\" ~ '^[a-z0-9_-]{1,127}$'", name="ck_users_login"
        ),
        sa.CheckConstraint("password_hash <> ''", name="ck_users_password_hash"),
        sa.CheckConstraint("role IN ('USER', 'ADMIN')", name="ck_users_role"),
        sa.CheckConstraint(
            "(status = 'PENDING' AND approved_at IS NULL) OR "
            "(status = 'ACTIVE' AND approved_at IS NOT NULL AND approved_at >= created_at)",
            name="ck_users_approval",
        ),
    )
    op.create_index("ix_users_status", "users", ["status"])

    op.create_table(
        "profiles",
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("display_name", sa.String(50), nullable=False),
        sa.Column("phone", sa.String(12), nullable=False),
        sa.Column("bank_name", sa.String(100), nullable=False),
        sa.Column("avatar_key", sa.String(64), nullable=False),
        sa.Column("building", sa.String(20)),
        sa.Column("apartment", sa.String(20)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("display_name ~ '[^[:space:]]'", name="ck_profiles_display_name"),
        sa.CheckConstraint("phone COLLATE \"C\" ~ '^[+]7[0-9]{10}$'", name="ck_profiles_phone"),
        sa.CheckConstraint("bank_name ~ '[^[:space:]]'", name="ck_profiles_bank_name"),
        sa.CheckConstraint("updated_at >= created_at", name="ck_profiles_updated_at"),
    )

    op.create_table(
        "sessions",
        sa.Column("id", sa.Uuid(), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("token_hash", sa.Text(), nullable=False, unique=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint(
            "expires_at = created_at + interval '720 hours'", name="ck_sessions_expires_at"
        ),
        sa.CheckConstraint("revoked_at >= created_at", name="ck_sessions_revoked_at"),
    )
    for column in ("user_id", "expires_at", "revoked_at"):
        op.create_index(f"ix_sessions_{column}", "sessions", [column])

    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON users, profiles, sessions TO dormeow_auth_app")


def downgrade() -> None:
    op.drop_table("sessions")
    op.drop_table("profiles")
    op.drop_table("users")
