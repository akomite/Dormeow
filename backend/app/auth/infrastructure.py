import re
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict
from datetime import datetime
from functools import lru_cache
from hashlib import sha256
from secrets import token_urlsafe
from threading import BoundedSemaphore
from uuid import UUID

from argon2 import PasswordHasher, Type
from argon2.exceptions import VerificationError
from sqlalchemy import RowMapping, text
from sqlalchemy.orm import Session

from backend.app.auth.application import AuthService, Credentials
from backend.app.auth.domain import (
    Account,
    DirectoryUser,
    Profile,
    SessionState,
    UserSummary,
)
from backend.app.shared.infrastructure.database import get_session_factory

TOKEN_PATTERN = re.compile(r"[A-Za-z0-9_-]{43}")


class Argon2Passwords:
    def __init__(self) -> None:
        self.hasher = PasswordHasher(
            memory_cost=19456, time_cost=2, parallelism=1, type=Type.ID
        )
        self.capacity = BoundedSemaphore(4)
        self.dummy_hash = self.hash(token_urlsafe(32))

    def hash(self, password: str) -> str:
        with self.capacity:
            return self.hasher.hash(password)

    def verify(self, stored_hash: str | None, password: str) -> bool:
        with self.capacity:
            try:
                self.hasher.verify(stored_hash or self.dummy_hash, password)
            except VerificationError:
                return False
        return stored_hash is not None


class SessionTokens:
    def issue(self) -> str:
        return token_urlsafe(32)

    def digest(self, token: str) -> str | None:
        if not TOKEN_PATTERN.fullmatch(token):
            return None
        return sha256(token.encode("ascii")).hexdigest()


def account_from_row(row: RowMapping) -> Account:
    return Account(row["id"], row["login"], row["status"])


def credentials_from_row(row: RowMapping) -> Credentials:
    return Credentials(account_from_row(row), row["role"], row["password_hash"])


class PostgresAuthRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    def create_account(
        self, login: str, password_hash: str, *, admin: bool = False
    ) -> Account | None:
        row = (
            self.db.execute(
                text("""
            INSERT INTO users (login, password_hash, status, role, approved_at)
            VALUES (:login, :password_hash, :status, :role, CASE WHEN :admin THEN now() END)
            ON CONFLICT (login) DO NOTHING
            RETURNING id, login, status
        """),
                {
                    "login": login,
                    "password_hash": password_hash,
                    "admin": admin,
                    "status": "ACTIVE" if admin else "PENDING",
                    "role": "ADMIN" if admin else "USER",
                },
            )
            .mappings()
            .one_or_none()
        )
        return account_from_row(row) if row is not None else None

    def credentials(self, login: str) -> Credentials | None:
        row = (
            self.db.execute(
                text("""
            SELECT id, login, status, role, password_hash FROM users WHERE login = :login
        """),
                {"login": login},
            )
            .mappings()
            .one_or_none()
        )
        return credentials_from_row(row) if row is not None else None

    def lock_accounts(self, *ids: UUID) -> dict[UUID, Credentials]:
        rows = self.db.execute(
            text("""
            SELECT id, login, status, role, password_hash
            FROM users WHERE id = ANY(:ids) ORDER BY id FOR UPDATE
        """),
            {"ids": list(ids)},
        ).mappings()
        return {row["id"]: credentials_from_row(row) for row in rows}

    def profile(self, account: Account) -> Profile | None:
        if account.status != "ACTIVE":
            return None
        row = (
            self.db.execute(
                text("""
            SELECT display_name, phone, bank_name, avatar_key, building, apartment
            FROM profiles WHERE user_id = :user_id
        """),
                {"user_id": account.id},
            )
            .mappings()
            .one_or_none()
        )
        return Profile(**row) if row is not None else None

    def create_session(
        self, user_id: UUID, token_hash: str, now: datetime, expires_at: datetime
    ) -> None:
        self.db.execute(
            text("""
            INSERT INTO sessions (user_id, token_hash, created_at, expires_at)
            VALUES (:user_id, :token_hash, :now, :expires_at)
        """),
            {
                "user_id": user_id,
                "token_hash": token_hash,
                "now": now,
                "expires_at": expires_at,
            },
        )

    def replace_profile(
        self, user_id: UUID, profile: Profile, *, keep_avatar: bool
    ) -> Profile:
        row = (
            self.db.execute(
                text("""
                INSERT INTO profiles (user_id, display_name, phone, bank_name, avatar_key, building, apartment)
                VALUES (:user_id, :display_name, :phone, :bank_name, :avatar_key, :building, :apartment)
                ON CONFLICT (user_id) DO UPDATE SET
                    display_name = EXCLUDED.display_name,
                    phone = EXCLUDED.phone,
                    bank_name = EXCLUDED.bank_name,
                    avatar_key = CASE WHEN :keep_avatar THEN profiles.avatar_key ELSE EXCLUDED.avatar_key END,
                    building = EXCLUDED.building,
                    apartment = EXCLUDED.apartment,
                    updated_at = clock_timestamp()
                RETURNING display_name, phone, bank_name, avatar_key, building, apartment
            """),
                {"user_id": user_id, "keep_avatar": keep_avatar, **asdict(profile)},
            )
            .mappings()
            .one()
        )
        return Profile(**row)

    def users(self) -> list[UserSummary]:
        rows = self.db.execute(
            text("""
            SELECT u.id, p.display_name, p.avatar_key
            FROM users AS u JOIN profiles AS p ON p.user_id = u.id
            WHERE u.status = 'ACTIVE'
            ORDER BY u.id
        """)
        ).mappings()
        return [UserSummary(**row) for row in rows]

    def user_profile(self, user_id: UUID) -> tuple[Account, Profile] | None:
        row = (
            self.db.execute(
                text("""
                SELECT u.id, u.login, u.status, p.display_name, p.phone, p.bank_name,
                       p.avatar_key, p.building, p.apartment
                FROM users AS u JOIN profiles AS p ON p.user_id = u.id
                WHERE u.id = :user_id AND u.status = 'ACTIVE'
            """),
                {"user_id": user_id},
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            return None
        return account_from_row(row), Profile(
            row["display_name"],
            row["phone"],
            row["bank_name"],
            row["avatar_key"],
            row["building"],
            row["apartment"],
        )

    def directory(self, ids: list[UUID]) -> dict[UUID, DirectoryUser]:
        rows = self.db.execute(
            text("""
            SELECT u.id, u.login, p.display_name, p.avatar_key
            FROM users AS u JOIN profiles AS p ON p.user_id = u.id
            WHERE u.id = ANY(:ids) AND u.status = 'ACTIVE'
        """),
            {"ids": ids},
        ).mappings()
        return {row["id"]: DirectoryUser(**row) for row in rows}

    def session(self, token_hash: str, now: datetime) -> SessionState | None:
        row = (
            self.db.execute(
                text("""
            SELECT u.id, u.login, u.status, s.expires_at
            FROM sessions AS s JOIN users AS u ON u.id = s.user_id
            WHERE s.token_hash = :token_hash AND s.revoked_at IS NULL AND s.expires_at > :now
        """),
                {"token_hash": token_hash, "now": now},
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            return None
        account = account_from_row(row)
        return SessionState(
            account, row["expires_at"], self.profile(account), token_hash
        )

    def revoke_session(self, token_hash: str, now: datetime) -> bool:
        revoked = self.db.execute(
            text("""
            UPDATE sessions SET revoked_at = :now
            WHERE token_hash = :token_hash AND revoked_at IS NULL AND expires_at > :now
            RETURNING id
        """),
            {"token_hash": token_hash, "now": now},
        ).scalar_one_or_none()
        return revoked is not None

    def replace_password(
        self, user_id: UUID, password_hash: str, now: datetime
    ) -> None:
        self.db.execute(
            text("""
            UPDATE users SET password_hash = :password_hash WHERE id = :user_id
        """),
            {"user_id": user_id, "password_hash": password_hash},
        )
        self.db.execute(
            text("""
            UPDATE sessions SET revoked_at = :now WHERE user_id = :user_id AND revoked_at IS NULL
        """),
            {"user_id": user_id, "now": now},
        )

    def purge_sessions(self, cutoff: datetime) -> int:
        self.db.execute(text("SET LOCAL lock_timeout = '2s'"))
        result = self.db.execute(
            text("""
            DELETE FROM sessions WHERE expires_at <= :cutoff OR revoked_at <= :cutoff
        """),
            {"cutoff": cutoff},
        )
        return result.rowcount

    def pending_accounts(self) -> list[Account]:
        rows = self.db.execute(
            text("""
            SELECT id, login, status FROM users WHERE status = 'PENDING' ORDER BY created_at, id
        """)
        ).mappings()
        return [account_from_row(row) for row in rows]

    def approve(self, user_id: UUID, now: datetime) -> None:
        self.db.execute(
            text("""
            UPDATE users SET status = 'ACTIVE', approved_at = :now WHERE id = :user_id
        """),
            {"user_id": user_id, "now": now},
        )

    def reject(self, user_id: UUID) -> None:
        self.db.execute(
            text("DELETE FROM users WHERE id = :user_id"), {"user_id": user_id}
        )

    def lock_admin_bootstrap(self) -> None:
        # Serialize concurrent initial administrator creation within the AUTH database.
        self.db.execute(text("SELECT pg_advisory_xact_lock(1146057293, 1)"))

    def has_admin(self) -> bool:
        return self.db.execute(
            text("SELECT EXISTS (SELECT 1 FROM users WHERE role = 'ADMIN')")
        ).scalar_one()


@contextmanager
def postgres_transaction() -> Iterator[PostgresAuthRepository]:
    with get_session_factory("auth").begin() as db:
        yield PostgresAuthRepository(db)


@lru_cache(maxsize=1)
def get_auth_service() -> AuthService:
    return AuthService(postgres_transaction, Argon2Passwords(), SessionTokens())
