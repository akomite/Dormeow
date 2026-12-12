from typing import cast

from alembic import context
from sqlalchemy import create_engine
from sqlalchemy.pool import NullPool

from backend.app.shared.infrastructure.database import MODULES, Module, database_url

section = context.config.config_ini_section
if section not in MODULES:
    raise ValueError("Select a database with -n auth, -n finance, or -n quotes")

if context.is_offline_mode():
    context.configure(dialect_name="postgresql", literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()
else:
    engine = create_engine(database_url(cast(Module, section), migration=True), poolclass=NullPool)
    try:
        with engine.connect() as connection:
            context.configure(connection=connection)
            with context.begin_transaction():
                context.run_migrations()
    finally:
        engine.dispose()
