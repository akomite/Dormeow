from functools import lru_cache
from os import environ
from typing import Literal

from sqlalchemy import URL, Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

Module = Literal["auth", "finance", "quotes"]
MODULES: tuple[Module, ...] = ("auth", "finance", "quotes")


def database_url(module: Module, *, migration: bool = False) -> URL:
    database = f"dormeow_{module}"
    suffix = "MIGRATION_PASSWORD" if migration else "DB_PASSWORD"
    password_name = f"{module.upper()}_{suffix}"
    password = environ.get(password_name)
    if not password:
        raise KeyError(password_name)

    role = "migration" if migration else "app"
    return URL.create(
        "postgresql+psycopg",
        username=f"{database}_{role}",
        password=password,
        host=environ.get("DORMEOW_DB_HOST", "localhost"),
        port=int(environ.get("DORMEOW_DB_PORT", "5432")),
        database=database,
    )


@lru_cache
def get_engine(module: Module) -> Engine:
    return create_engine(
        database_url(module),
        hide_parameters=True,
        pool_pre_ping=True,
        pool_timeout=2,
        connect_args={"connect_timeout": 2},
    )


@lru_cache
def get_session_factory(module: Module) -> sessionmaker[Session]:
    return sessionmaker(bind=get_engine(module))
