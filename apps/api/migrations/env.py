from alembic import context

from studgroup_api.config import Settings
from studgroup_api.storage.academic_group_models import SCHEMA
from studgroup_api.storage.bootstrap_models import public_bootstrap_jobs
from studgroup_api.storage.database import Base, Database
from studgroup_api.storage.telegram_connection_models import telegram_group_connections

target_metadata = Base.metadata
assert telegram_group_connections.metadata is target_metadata
assert public_bootstrap_jobs.metadata is target_metadata


def include_name(name, type_, parent_names):
    if type_ == "schema":
        return name in (None, SCHEMA)
    if type_ == "table":
        return parent_names.get("schema_name") == SCHEMA
    return True


def run_migrations_offline() -> None:
    settings = Settings()
    context.configure(
        url=settings.database_url.get_secret_value(),
        target_metadata=target_metadata,
        literal_binds=True,
        include_schemas=True,
        include_name=include_name,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    database = Database(Settings())
    try:
        with database.engine.connect() as connection:
            context.configure(
                connection=connection, target_metadata=target_metadata,
                include_schemas=True, include_name=include_name,
            )
            with context.begin_transaction():
                context.run_migrations()
    finally:
        database.close()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
