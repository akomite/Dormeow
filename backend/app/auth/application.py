from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Protocol
from uuid import UUID

from backend.app.auth.domain import (
    SESSION_LIFETIME,
    SESSION_RETENTION,
    Account,
    AuthError,
    DirectoryUser,
    Profile,
    SessionState,
    UserSummary,
    normalize_login,
    validate_password,
)


@dataclass(frozen=True)
class Credentials:
    account: Account
    role: str
    password_hash: str = field(repr=False)


class Passwords(Protocol):
    def hash(self, password: str) -> str: ...
    def verify(self, stored_hash: str | None, password: str) -> bool: ...


class Tokens(Protocol):
    def issue(self) -> str: ...
    def digest(self, token: str) -> str | None: ...


class Repository(Protocol):
    def create_account(
        self, login: str, password_hash: str, *, admin: bool = False
    ) -> Account | None: ...
    def credentials(self, login: str) -> Credentials | None: ...
    def lock_accounts(self, *ids: UUID) -> dict[UUID, Credentials]: ...
    def profile(self, account: Account) -> Profile | None: ...
    def replace_profile(
        self, user_id: UUID, profile: Profile, *, keep_avatar: bool
    ) -> Profile: ...
    def users(self) -> list[UserSummary]: ...
    def directory(self, ids: list[UUID]) -> dict[UUID, DirectoryUser]: ...
    def user_profile(self, user_id: UUID) -> tuple[Account, Profile] | None: ...
    def create_session(
        self, user_id: UUID, token_hash: str, now: datetime, expires_at: datetime
    ) -> None: ...
    def session(self, token_hash: str, now: datetime) -> SessionState | None: ...
    def revoke_session(self, token_hash: str, now: datetime) -> bool: ...
    def replace_password(
        self, user_id: UUID, password_hash: str, now: datetime
    ) -> None: ...
    def purge_sessions(self, cutoff: datetime) -> int: ...
    def pending_accounts(self) -> list[Account]: ...
    def approve(self, user_id: UUID, now: datetime) -> None: ...
    def reject(self, user_id: UUID) -> None: ...
    def lock_admin_bootstrap(self) -> None: ...
    def has_admin(self) -> bool: ...


Transaction = Callable[[], AbstractContextManager[Repository]]


def utc_now() -> datetime:
    return datetime.now(UTC)


class AuthService:
    def __init__(
        self,
        transaction: Transaction,
        passwords: Passwords,
        tokens: Tokens,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self.transaction = transaction
        self.passwords = passwords
        self.tokens = tokens
        self.clock = clock

    def register(self, login: str, password: str, confirmation: str) -> Account:
        login = normalize_login(login)
        validate_password(password, confirmation)
        password_hash = self.passwords.hash(password)
        with self.transaction() as repository:
            account = repository.create_account(login, password_hash)
            if account is None:
                raise AuthError("LOGIN_TAKEN")
        return account

    def authenticate(self, login: str, password: str) -> Credentials:
        login = normalize_login(login)
        with self.transaction() as repository:
            candidate = repository.credentials(login)

        if not self.passwords.verify(
            candidate.password_hash if candidate else None, password
        ):
            raise AuthError("INVALID_CREDENTIALS")
        if candidate is None:
            raise AuthError("INVALID_CREDENTIALS")
        return candidate

    def login(self, login: str, password: str) -> tuple[SessionState, str]:
        candidate = self.authenticate(login, password)
        token = self.tokens.issue()
        token_hash = self.tokens.digest(token)
        if token_hash is None:
            raise RuntimeError("Token generator produced an invalid token")

        with self.transaction() as repository:
            account = repository.lock_accounts(candidate.account.id).get(
                candidate.account.id
            )
            if account is None or account.password_hash != candidate.password_hash:
                raise AuthError("INVALID_CREDENTIALS")
            now = self.clock()
            expires_at = now + SESSION_LIFETIME
            repository.create_session(account.account.id, token_hash, now, expires_at)
            session = SessionState(
                account.account,
                expires_at,
                repository.profile(account.account),
                token_hash,
            )
        return session, token

    def session(self, token: str | None) -> SessionState:
        token_hash = self.tokens.digest(token) if token else None
        if token_hash is None:
            raise AuthError("AUTH_REQUIRED")
        return self.session_by_hash(token_hash)

    def session_by_hash(self, token_hash: str) -> SessionState:
        with self.transaction() as repository:
            session = repository.session(token_hash, self.clock())
        if session is None:
            raise AuthError("AUTH_REQUIRED")
        return session

    def logout(self, session: SessionState) -> None:
        with self.transaction() as repository:
            if not repository.revoke_session(session.token_hash, self.clock()):
                raise AuthError("AUTH_REQUIRED")

    @staticmethod
    def require_active(session: SessionState) -> None:
        if session.account.status != "ACTIVE":
            raise AuthError("ACCOUNT_PENDING")

    def require_complete(self, session: SessionState) -> None:
        self.require_active(session)
        if session.profile is None:
            raise AuthError("PROFILE_REQUIRED")

    def replace_profile(
        self, session: SessionState, profile: Profile, *, keep_avatar: bool
    ) -> Profile:
        self.require_active(session)
        with self.transaction() as repository:
            repository.lock_accounts(session.account.id)
            current = repository.session(session.token_hash, self.clock())
            if current is None or current.account.id != session.account.id:
                raise AuthError("AUTH_REQUIRED")
            self.require_active(current)
            return repository.replace_profile(
                current.account.id, profile, keep_avatar=keep_avatar
            )

    def users(self, session: SessionState) -> list[UserSummary]:
        self.require_complete(session)
        with self.transaction() as repository:
            return repository.users()

    def directory(self, ids: list[UUID]) -> dict[UUID, DirectoryUser]:
        with self.transaction() as repository:
            return repository.directory(ids)

    def user_profile(
        self, session: SessionState, user_id: UUID
    ) -> tuple[Account, Profile]:
        self.require_complete(session)
        with self.transaction() as repository:
            result = repository.user_profile(user_id)
        if result is None:
            raise AuthError("RESOURCE_NOT_FOUND")
        return result

    def change_password(
        self,
        session: SessionState,
        old_password: str,
        new_password: str,
        confirmation: str,
    ) -> None:
        validate_password(new_password, confirmation, name="new_password")
        # Keep the same generic response for a wrong old password.
        if not 1 <= len(old_password) <= 30:
            raise AuthError("INVALID_CREDENTIALS")
        candidate = self.authenticate(session.account.login, old_password)
        new_hash = self.passwords.hash(new_password)

        with self.transaction() as repository:
            current = repository.lock_accounts(session.account.id).get(
                session.account.id
            )
            now = self.clock()
            if current is None or repository.session(session.token_hash, now) is None:
                raise AuthError("AUTH_REQUIRED")
            if current.password_hash != candidate.password_hash:
                raise AuthError("INVALID_CREDENTIALS")
            repository.replace_password(current.account.id, new_hash, now)

    def cleanup_sessions(self) -> int:
        with self.transaction() as repository:
            return repository.purge_sessions(self.clock() - SESSION_RETENTION)


class AdminService:
    def __init__(self, auth: AuthService) -> None:
        self.auth = auth

    def bootstrap(self, login: str, password: str, confirmation: str) -> Account:
        login = normalize_login(login)
        validate_password(password, confirmation)
        password_hash = self.auth.passwords.hash(password)
        with self.auth.transaction() as repository:
            repository.lock_admin_bootstrap()
            if repository.has_admin():
                raise AuthError("ADMIN_ALREADY_CONFIGURED")
            account = repository.create_account(login, password_hash, admin=True)
            if account is None:
                raise AuthError("LOGIN_TAKEN")
        return account

    def list_pending(self, actor: Credentials) -> list[Account]:
        with self.auth.transaction() as repository:
            self._check_admin(actor, repository.lock_accounts(actor.account.id))
            return repository.pending_accounts()

    def moderate(self, actor: Credentials, user_id: UUID, *, approve: bool) -> None:
        with self.auth.transaction() as repository:
            locked = repository.lock_accounts(actor.account.id, user_id)
            self._check_admin(actor, locked)
            target = locked.get(user_id)
            if target is None or target.account.status != "PENDING":
                raise AuthError("NOT_PENDING")
            if approve:
                repository.approve(user_id, self.auth.clock())
            else:
                repository.reject(user_id)

    def reset_password(
        self,
        actor: Credentials,
        user_id: UUID,
        password: str,
        confirmation: str,
        *,
        identity_verified: bool,
    ) -> None:
        if not identity_verified:
            raise AuthError("IDENTITY_VERIFICATION_REQUIRED")
        validate_password(password, confirmation)
        password_hash = self.auth.passwords.hash(password)
        with self.auth.transaction() as repository:
            locked = repository.lock_accounts(actor.account.id, user_id)
            self._check_admin(actor, locked)
            if user_id not in locked:
                raise AuthError("RESOURCE_NOT_FOUND")
            repository.replace_password(user_id, password_hash, self.auth.clock())

    @staticmethod
    def _check_admin(actor: Credentials, locked: dict[UUID, Credentials]) -> None:
        current = locked.get(actor.account.id)
        if (
            current is None
            or current.role != "ADMIN"
            or current.account.status != "ACTIVE"
            or current.password_hash != actor.password_hash
        ):
            raise AuthError("ACCESS_DENIED")
