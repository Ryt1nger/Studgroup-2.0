from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from studgroup_api.adapters.admin_diagnostics import publish
from studgroup_api.config import Settings
from studgroup_api.domain.health import DependencyUnavailable


class Base(DeclarativeBase):
    """Future ORM models share this migration metadata."""


class Database:
    def __init__(self, settings: Settings) -> None:
        connect_args: dict[str, Any] = {"connect_timeout": 3, "options": "-c statement_timeout=3000"}
        if settings.database_ca_file is not None:
            if not Path(settings.database_ca_file).is_file():
                raise RuntimeError("Database CA file unavailable")
            connect_args["sslrootcert"] = settings.database_ca_file
        self.engine = create_engine(
            settings.database_url.get_secret_value(),
            pool_pre_ping=True,
            isolation_level="READ COMMITTED",
            pool_size=5,
            max_overflow=0,
            pool_timeout=3,
            pool_recycle=300,
            hide_parameters=True,
            connect_args=connect_args,
        )
        self.sessions = sessionmaker(self.engine, expire_on_commit=False)

    @contextmanager
    def transaction(self) -> Iterator[Session]:
        # SQLAlchemy commits on success, rolls back on exception and closes the session.
        with self.sessions.begin() as session:
            yield session
        for code, run in session.info.pop("sg_notices", []):
            publish(code, run=run)

    def check(self) -> None:
        try:
            with self.engine.connect() as connection:
                connection.execute(text("SELECT 1")).scalar_one()
                connection.execute(text("SELECT id FROM studgroup_product.institutions WHERE id = 'ranepa'")).scalar_one()
                connection.execute(text("SELECT id FROM studgroup_product.academic_groups WHERE false"))
                connection.execute(text("SELECT group_id FROM studgroup_product.public_bootstrap_jobs WHERE false"))
                connection.execute(text("SELECT group_id FROM studgroup_product.public_schedule WHERE false"))
                connection.execute(text("SELECT group_id FROM studgroup_product.telegram_group_connections WHERE false"))
        except SQLAlchemyError:
            raise DependencyUnavailable() from None

    def close(self) -> None:
        self.engine.dispose()
