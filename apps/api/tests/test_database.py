import os

import pytest
from sqlalchemy import text

from studgroup_api.config import Settings
from studgroup_api.main import create_app
from studgroup_api.storage.database import Database

pytestmark = pytest.mark.integration


@pytest.mark.anyio
async def test_live_postgres_and_transaction(client_factory) -> None:
    if not os.getenv("SG_DATABASE_URL"):
        pytest.skip("Set SG_DATABASE_URL for isolated PostgreSQL integration tests")
    settings = Settings(environment="test")
    database = Database(settings)
    try:
        database.check()
        with database.transaction() as session:
            assert session.execute(text("SELECT 1")).scalar_one() == 1
        with pytest.raises(RuntimeError), database.transaction() as session:
            session.execute(text("CREATE TEMP TABLE sg_rollback_probe (id integer)"))
            raise RuntimeError("intentional rollback")
        with database.transaction() as session:
            assert session.execute(text("SELECT to_regclass('pg_temp.sg_rollback_probe')")).scalar_one() is None
        with database.transaction() as session:
            for table in ("users", "telegram_accounts", "registration_sessions", "auth_sessions", "auth_token_keys", "consumed_proofs"):
                assert session.execute(text("SELECT to_regclass(:name)"), {"name": table}).scalar_one() is None
        async with client_factory(create_app(settings)) as client:
            response = await client.get("/readyz")
            if os.getenv("SG_YDB_ENDPOINT"):
                assert response.status_code == 200
                assert response.json() == {"status": "ok"}
            else:
                assert response.status_code == 503
    finally:
        database.close()
