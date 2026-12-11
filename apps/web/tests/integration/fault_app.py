"""Test-only fault injection at the existing backend dependency boundary."""
from studgroup_api.main import create_app
from studgroup_api.storage.database import Database


def fail_check(self: Database) -> None:
    raise RuntimeError("synthetic-secret")


Database.check = fail_check
app = create_app()
