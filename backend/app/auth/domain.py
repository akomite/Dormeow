import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID

LOGIN_PATTERN = r"^[A-Za-z0-9_-]+$"
PASSWORD_PATTERN = r"^[A-Za-zА-Яа-яЁё0-9!-/:-@\[-`{-~]+$"
SESSION_LIFETIME = timedelta(days=30)
SESSION_RETENTION = timedelta(days=30)
DEFAULT_AVATAR = "cat_01"
AVATAR_KEYS = (DEFAULT_AVATAR, "cat_02")
PHONE_PATTERN = re.compile(
    r"(?:\+7|8)[ \t\u00a0\u202f-]*(?:\([0-9]{3}\)|[0-9]{3})(?:[ \t\u00a0\u202f-]*[0-9]){7}"
)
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

    @classmethod
    def from_input(
        cls,
        display_name: str,
        phone: str,
        bank_name: str,
        avatar_key: str,
        building: str | None,
        apartment: str | None,
    ) -> "Profile":
        for name, value, max_length in (
            ("display_name", display_name, 50),
            ("bank_name", bank_name, 100),
        ):
            if not value.strip() or len(value) > max_length or "\x00" in value:
                raise AuthError("VALIDATION_ERROR", field_name=name)
        if len(phone) > 40 or PHONE_PATTERN.fullmatch(phone.strip()) is None:
            raise AuthError("VALIDATION_ERROR", field_name="phone")
        if avatar_key not in AVATAR_KEYS:
            raise AuthError("VALIDATION_ERROR", field_name="avatar_key")
        for name, value in (("building", building), ("apartment", apartment)):
            if value is not None and (len(value) > 20 or "\x00" in value):
                raise AuthError("VALIDATION_ERROR", field_name=name)
        digits = re.sub(r"[^0-9]", "", phone)
        return cls(
            display_name,
            "+7" + digits[1:],
            bank_name,
            avatar_key,
            building if building and building.strip() else None,
            apartment if apartment and apartment.strip() else None,
        )


@dataclass(frozen=True)
class UserSummary:
    id: UUID
    display_name: str
    avatar_key: str


@dataclass(frozen=True)
class SessionState:
    account: Account
    expires_at: datetime
    profile: Profile | None
    token_hash: str = field(repr=False)
