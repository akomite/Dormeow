import logging
from dataclasses import asdict
from datetime import datetime
from typing import Annotated
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from fastapi.security import APIKeyCookie
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import OperationalError
from sqlalchemy.exc import TimeoutError as DatabaseTimeout

from backend.app.auth.application import AuthService
from backend.app.auth.csrf import CSRF_COOKIE, SESSION_COOKIE, AuthSettings
from backend.app.auth.domain import (
    AVATAR_KEYS,
    DEFAULT_AVATAR,
    LOGIN_PATTERN,
    PASSWORD_PATTERN,
    SESSION_LIFETIME,
    AccountStatus,
    AuthError,
    SessionState,
)
from backend.app.auth.domain import Account as DomainAccount
from backend.app.auth.domain import Profile as DomainProfile
from backend.app.auth.infrastructure import get_auth_service
from backend.app.auth.rate_limit import Limit, RateLimited
from backend.app.shared.api_error import ApiError

logger = logging.getLogger(__name__)
MOSCOW = ZoneInfo("Europe/Moscow")
REQUEST_FIELDS = {
    "login",
    "password",
    "password_confirmation",
    "old_password",
    "new_password",
    "display_name",
    "phone",
    "bank_name",
    "avatar_key",
    "building",
    "apartment",
    "user_id",
    "author_id",
    "quote_id",
    "text",
    "pair_id",
    "operation_id",
    "counterparty_id",
    "direction",
    "amount",
    "reason",
    "expected_version",
    "expected_balance",
    "limit",
    "cursor",
    "Idempotency-Key",
}


class AuthModel(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


LoginName = Annotated[str, Field(min_length=1, max_length=127, pattern=LOGIN_PATTERN)]
NewPassword = Annotated[
    str,
    Field(
        min_length=6,
        max_length=30,
        pattern=PASSWORD_PATTERN,
        repr=False,
        json_schema_extra={"writeOnly": True},
    ),
]


class Register(AuthModel):
    login: LoginName
    password: NewPassword
    password_confirmation: NewPassword


class Login(AuthModel):
    login: LoginName
    password: Annotated[
        str,
        Field(
            min_length=1,
            max_length=30,
            repr=False,
            json_schema_extra={"writeOnly": True},
        ),
    ]


class ChangePassword(AuthModel):
    old_password: Annotated[
        str, Field(repr=False, json_schema_extra={"writeOnly": True})
    ]
    new_password: NewPassword
    password_confirmation: NewPassword


class Account(AuthModel):
    id: UUID
    login: LoginName
    status: AccountStatus

    @classmethod
    def from_account(cls, account: DomainAccount) -> "Account":
        return cls(id=account.id, login=account.login, status=account.status)


class Profile(AuthModel):
    id: UUID
    login: LoginName
    display_name: Annotated[str, Field(min_length=1, max_length=50)]
    phone: Annotated[str, Field(pattern=r"^\+7[0-9]{10}$")]
    bank_name: Annotated[str, Field(min_length=1, max_length=100)]
    avatar_key: Annotated[str, Field(max_length=64)]
    building: Annotated[str, Field(max_length=20)] | None
    apartment: Annotated[str, Field(max_length=20)] | None

    @classmethod
    def from_profile(cls, account: DomainAccount, profile: DomainProfile) -> "Profile":
        return cls(id=account.id, login=account.login, **asdict(profile))


class ProfileInput(AuthModel):
    display_name: Annotated[str, Field(min_length=1, max_length=50)]
    phone: Annotated[str, Field(min_length=1, max_length=40)]
    bank_name: Annotated[str, Field(min_length=1, max_length=100)]
    avatar_key: Annotated[str, Field(max_length=64)] = DEFAULT_AVATAR
    building: Annotated[str, Field(max_length=20)] | None = None
    apartment: Annotated[str, Field(max_length=20)] | None = None


class UserSummary(AuthModel):
    id: UUID
    display_name: Annotated[str, Field(min_length=1, max_length=50)]
    avatar_key: Annotated[str, Field(max_length=64)]


class Avatar(AuthModel):
    key: str
    url: str


class Me(Account):
    profile_completed: bool
    profile: Profile | None
    session_expires_at: datetime = Field(
        description="ISO 8601 in Europe/Moscow (+03:00)"
    )


class Csrf(AuthModel):
    csrf_token: str = Field(repr=False)


class ErrorDetails(AuthModel):
    code: str
    message: str
    details: dict
    request_id: UUID


class Error(AuthModel):
    error: ErrorDetails


ERRORS = {
    "AUTH_REQUIRED": (401, "An active session is required."),
    "INVALID_CREDENTIALS": (401, "Invalid credentials."),
    "CSRF_INVALID": (403, "CSRF validation failed."),
    "ACCESS_DENIED": (403, "Access denied."),
    "ACCOUNT_PENDING": (403, "Account approval is required."),
    "PROFILE_REQUIRED": (403, "A complete profile is required."),
    "RESOURCE_NOT_FOUND": (404, "Resource not found."),
    "LOGIN_TAKEN": (409, "This login is already in use."),
    "FINANCE_STATE_CHANGED": (409, "The pair state has changed."),
    "ZERO_BALANCE": (409, "The balance is zero."),
    "OPERATION_NOT_CANCELLABLE": (409, "This operation cannot be cancelled."),
    "IDEMPOTENCY_CONFLICT": (409, "The key was already used for a different command."),
    "CURSOR_STALE": (409, "The history has changed. Start pagination again."),
    "VALIDATION_ERROR": (422, "Invalid request."),
    "RATE_LIMITED": (429, "Too many requests."),
    "INTERNAL_ERROR": (500, "An internal error occurred."),
    "SERVICE_UNAVAILABLE": (503, "Service temporarily unavailable."),
}
CACHE_HEADERS = {"Cache-Control": "no-store"}
CSRF_HEADER = {
    "parameters": [
        {
            "name": "X-CSRF-Token",
            "in": "header",
            "required": True,
            "schema": {"type": "string"},
        }
    ],
}


def error_response(
    code: str, request_id: UUID, *, details: dict | None = None
) -> JSONResponse:
    status_code, message = ERRORS[code]
    headers = CACHE_HEADERS.copy()
    if code == "RATE_LIMITED":
        headers["Retry-After"] = str(details["retry_after"])
    error = Error(
        error=ErrorDetails(
            code=code, message=message, details=details or {}, request_id=request_id
        )
    )
    return JSONResponse(
        error.model_dump(mode="json"), status_code=status_code, headers=headers
    )


class AuthRoute(APIRoute):
    def get_route_handler(self):
        handle = super().get_route_handler()

        async def route(request: Request) -> Response:
            request_id = uuid4()
            try:
                response = await handle(request)
            except RequestValidationError as error:
                fields = []
                for item in error.errors():
                    loc = item["loc"]
                    name = (
                        loc[1] if len(loc) == 2 and loc[1] in REQUEST_FIELDS else "body"
                    )
                    fields.append({"path": name, "code": item["type"]})
                return error_response(
                    "VALIDATION_ERROR", request_id, details={"fields": fields}
                )
            except RateLimited as error:
                return error_response(
                    error.code, request_id, details={"retry_after": error.retry_after}
                )
            except ApiError as error:
                details = error.details
                if error.code == "VALIDATION_ERROR":
                    details = {
                        "fields": [{"path": error.field_name, "code": "invalid_value"}]
                    }
                return error_response(error.code, request_id, details=details)
            except (OperationalError, DatabaseTimeout):
                return error_response("SERVICE_UNAVAILABLE", request_id)
            except Exception:
                logger.error("API request failed; request_id=%s", request_id)
                return error_response("INTERNAL_ERROR", request_id)

            response.headers.update(CACHE_HEADERS)
            return response

        return route


def errors(*statuses: int) -> dict[int, dict]:
    codes = (403, 422, 429, 500, 503, *statuses)
    responses = {code: {"model": Error} for code in codes}
    responses[429]["headers"] = {
        "Retry-After": {"schema": {"type": "integer", "minimum": 1}},
    }
    return responses


router = APIRouter(prefix="/api/v1/auth", tags=["AUTH"], route_class=AuthRoute)
profiles_router = APIRouter(prefix="/api/v1", tags=["AUTH"], route_class=AuthRoute)
AVATAR_PATH = "/assets/avatars"
Auth = Annotated[AuthService, Depends(get_auth_service)]
Cookie = Annotated[
    str | None,
    Depends(
        APIKeyCookie(name=SESSION_COOKIE, scheme_name="sessionCookie", auto_error=False)
    ),
]


def settings(request: Request) -> AuthSettings:
    return request.app.state.auth_settings


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def require_csrf(request: Request) -> None:
    config = settings(request)
    if config.secure_cookies and request.url.scheme != "https":
        raise AuthError("CSRF_INVALID")
    config.check_origin(request.headers.getlist("origin"))
    config.verify_csrf(
        request.headers.getlist("x-csrf-token"),
        request.cookies.get(SESSION_COOKIE),
        request.cookies.get(CSRF_COOKIE),
    )


def secure_cookie(request: Request) -> bool:
    return settings(request).secure_cookies or request.url.scheme == "https"


def clear_cookie(request: Request, response: Response, cookie: str) -> None:
    response.delete_cookie(
        cookie, secure=secure_cookie(request), httponly=True, samesite="lax"
    )


def current_session(request: Request, token: Cookie, auth: Auth) -> SessionState:
    session = auth.session(token)
    request.app.state.auth_limits.consume(
        Limit("account", str(session.account.id), 120, 60)
    )
    return session


CurrentSession = Annotated[SessionState, Depends(current_session)]


def me_response(session: SessionState) -> Me:
    profile = session.profile
    account = session.account
    return Me(
        id=account.id,
        login=account.login,
        status=account.status,
        profile_completed=profile is not None,
        profile=Profile.from_profile(account, profile) if profile else None,
        session_expires_at=session.expires_at.astimezone(MOSCOW),
    )


@router.get("/csrf", operation_id="csrf", responses=errors())
def csrf(request: Request, response: Response) -> Csrf:
    config = settings(request)
    config.check_origin(request.headers.getlist("origin"), required=False)
    request.app.state.auth_limits.consume(Limit("csrf", client_ip(request), 120, 60))
    token, guest = config.csrf_token(
        request.cookies.get(SESSION_COOKIE), request.cookies.get(CSRF_COOKIE)
    )
    if guest is not None:
        response.set_cookie(
            CSRF_COOKIE,
            guest,
            secure=secure_cookie(request),
            httponly=True,
            samesite="lax",
        )
    return Csrf(csrf_token=token)


@router.post(
    "/register",
    status_code=201,
    operation_id="register",
    responses=errors(409),
    openapi_extra=CSRF_HEADER,
)
def register(request: Request, data: Register, auth: Auth) -> Account:
    require_csrf(request)
    request.app.state.auth_limits.consume(
        Limit("register", client_ip(request), 5, 3600)
    )
    if token := request.cookies.get(SESSION_COOKIE):
        try:
            auth.session(token)
        except AuthError as error:
            if error.code != "AUTH_REQUIRED":
                raise
        else:
            raise AuthError("ACCESS_DENIED")
    return Account.from_account(
        auth.register(data.login, data.password, data.password_confirmation)
    )


@router.post(
    "/login",
    operation_id="login",
    responses={
        **errors(401),
        200: {"headers": {"Set-Cookie": {"schema": {"type": "string"}}}},
    },
    openapi_extra=CSRF_HEADER,
)
def login(request: Request, response: Response, data: Login, auth: Auth) -> Me:
    require_csrf(request)
    with request.app.state.auth_limits.login_attempt(
        data.login.lower(), client_ip(request), settings(request).login_ip_limit
    ):
        session, token = auth.login(data.login, data.password)
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=int(SESSION_LIFETIME.total_seconds()),
        secure=secure_cookie(request),
        httponly=True,
        samesite="lax",
    )
    clear_cookie(request, response, CSRF_COOKIE)
    return me_response(session)


@router.get("/me", operation_id="me", responses=errors(401))
def me(session: CurrentSession) -> Me:
    return me_response(session)


@profiles_router.put(
    "/profiles/me",
    operation_id="putProfile",
    responses=errors(401),
    openapi_extra=CSRF_HEADER,
)
def put_profile(
    request: Request, data: ProfileInput, auth: Auth, session: CurrentSession
) -> Profile:
    require_csrf(request)
    profile = DomainProfile.from_input(**data.model_dump())
    saved = auth.replace_profile(
        session, profile, keep_avatar="avatar_key" not in data.model_fields_set
    )
    return Profile.from_profile(session.account, saved)


@profiles_router.get("/users", operation_id="users", responses=errors(401))
def users(auth: Auth, session: CurrentSession) -> list[UserSummary]:
    return [UserSummary(**asdict(summary)) for summary in auth.users(session)]


@profiles_router.get(
    "/users/{user_id}", operation_id="user", responses=errors(401, 404)
)
def user(user_id: UUID, auth: Auth, session: CurrentSession) -> Profile:
    account, profile = auth.user_profile(session, user_id)
    return Profile.from_profile(account, profile)


@profiles_router.get("/avatars", operation_id="avatars", responses=errors(401))
def avatars(auth: Auth, session: CurrentSession) -> list[Avatar]:
    auth.require_active(session)
    return [Avatar(key=key, url=f"{AVATAR_PATH}/{key}.svg") for key in AVATAR_KEYS]


@router.post(
    "/logout",
    status_code=204,
    operation_id="logout",
    responses=errors(401),
    openapi_extra=CSRF_HEADER,
)
def logout(request: Request, auth: Auth, session: CurrentSession) -> Response:
    require_csrf(request)
    auth.logout(session)
    response = Response(status_code=204)
    clear_cookie(request, response, SESSION_COOKIE)
    clear_cookie(request, response, CSRF_COOKIE)
    return response


@router.post(
    "/change-password",
    status_code=204,
    operation_id="changePassword",
    responses=errors(401),
    openapi_extra=CSRF_HEADER,
)
def change_password(
    request: Request, data: ChangePassword, auth: Auth, session: CurrentSession
) -> Response:
    require_csrf(request)
    auth.change_password(
        session, data.old_password, data.new_password, data.password_confirmation
    )
    response = Response(status_code=204)
    clear_cookie(request, response, SESSION_COOKIE)
    clear_cookie(request, response, CSRF_COOKIE)
    return response
