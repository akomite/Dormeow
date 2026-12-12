import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID

LOGIN_PATTERN = r"^[A-Za-z0-9_-]+$"
PASSWORD_PATTERN = r"^[A-Za-zА-Яа-яЁё0-9!-/:-@\[-`{-~]+$"
SESSION_LIFETIME = timedelta(days=30)
SESSION_RETENTION = timedelta(days=30)
AccountStatus = Literal["PENDING", "ACTIVE"]


class AuthError(Exception):
    def __init__(self, code: str, *, field_name: str | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.field_name = field_name


def normalize_login(login: str) -> str:
    if not 1 <= len(login) <= 127 or re.fullmatch(LOGIN_PATTERN, login) is None:
        raise AuthError("VALIDATION_ERROR", field_name="login")
    return login.lower()


def validate_password(
    password: str, confirmation: str, *, name: str = "password"
) -> None:
    if not 6 <= len(password) <= 30 or re.fullmatch(PASSWORD_PATTERN, password) is None:
        raise AuthError("VALIDATION_ERROR", field_name=name)
    if password != confirmation:
        raise AuthError("VALIDATION_ERROR", field_name="password_confirmation")


@dataclass(frozen=True)
class Account:
    id: UUID
    login: str
    status: AccountStatus


@dataclass(frozen=True)
class Profile:
    display_name: str
    phone: str
    bank_name: str
    avatar_key: str
    building: str | None
    apartment: str | None


@dataclass(frozen=True)
class SessionState:
    account: Account
    expires_at: datetime
    profile: Profile | None
    token_hash: str = field(repr=False)
