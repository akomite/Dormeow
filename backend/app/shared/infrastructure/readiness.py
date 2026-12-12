from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from backend.app.shared.infrastructure.database import MODULES, Module, get_engine


def database_ready(module: Module) -> bool:
    try:
        with get_engine(module).connect() as connection:
            connection.execute(text("SET LOCAL statement_timeout = '2s'"))
            connection.execute(text("SELECT 1"))
    except (KeyError, ValueError, SQLAlchemyError):
        return False
    return True


def databases_ready() -> bool:
    results = [database_ready(module) for module in MODULES]
    return all(results)
