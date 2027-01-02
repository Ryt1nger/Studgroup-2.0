"""Versioned schema and exact metadata verification. No DDL at API startup."""

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import ydb

from studgroup_api.observability import emit_event

SCHEMA_DIR = Path(__file__).parent / "ydb_migrations"
# Append-only manifest. Checksums are of the exact file bytes, not a
# cumulative digest. Changing a published migration fails at import.
MANIFEST = (
    (1, "0001_registration_identity.yql", "920dd42f59cd4b55aa25e71bcf200a5feac8c3842f870bf09cfd38a8540b7cb1"),
    (2, "0002_registration_academic_groups.yql", "090dd56df544721e5d089c34c6a6d1c82f432cc10e817c6496a6f81db052923d"),
    (3, "0003_university_account_storage.yql", "4f95d1b31e0c1136f2f19d7a5afb7a840e9dfe673ba1531c8ae2bb93b3e152f8"),
    (4, "0004_telegram_connection.yql", "f057250efb9a53a7c2966818f722e9eec4b48f88da532a503751c23475a16ec3"),
    (5, "0005_registration_bootstrap.yql", "90c180fa9437a5ededafedbac5e547d6fd90ea1f81712be04bf996f2fa956a5d"),
    (6, "0006_telegram_onboarding.yql", "e10478a46680424b33d8a6c0baa8bb2d4130b27f07705c4ddb2dfbc67730a0c6"),
    (7, "0007_client_enrollment.yql", "a713ccf8afede9d8c3cb108a9d6e3cca88291ad3dcaeb8e47b7ce9f2c7d3a3a8"),
    (8, "0008_lk_browser_sessions.yql", "633503a2172a6d11946797afecbcc96dfecaece4a47ac758155560defb28ca08"),
    (9, "0009_personal_collection.yql", "d86f35f396b02d3124031da5d291bca934046c553e8f5c4e0cc0081cc591f5c8"),
)


@dataclass(frozen=True)
class TableSpec:
    keys: tuple[str, ...]
    columns: dict[str, str]
    ddl: str

    @property
    def key(self) -> str:
        if len(self.keys) != 1:
            raise RuntimeError("Single-key operation on composite YDB key")
        return self.keys[0]


def load_schema(path: Path) -> tuple[str, dict[str, TableSpec]]:
    raw = path.read_bytes()
    tables: dict[str, TableSpec] = {}
    for statement in raw.decode("utf-8").split(";"):
        statement = statement.strip()
        if not statement:
            continue
        match = re.fullmatch(
            r"CREATE TABLE IF NOT EXISTS ([a-z_]+) \((.*)\)", statement, re.S,
        )
        if match is None:
            raise RuntimeError("Invalid versioned YDB schema")
        name, body = match.groups()
        columns: dict[str, str] = {}
        nonnull: set[str] = set()
        pk = re.search(r",\s*PRIMARY KEY \(([^()]+)\)\s*$", body)
        if pk is None:
            raise RuntimeError("Missing versioned YDB primary key")
        keys = tuple(part.strip() for part in pk[1].split(","))
        if any(re.fullmatch(r"[a-z_]+", key) is None for key in keys) or len(set(keys)) != len(keys):
            raise RuntimeError("Invalid versioned YDB primary key")
        for line in body[:pk.start()].strip().split(","):
            part = line.strip()
            col = re.fullmatch(r"([a-z_][a-z0-9_]*) (Utf8|Uint32|Uint64|Int64|Bool|String|Timestamp)( NOT NULL)?", part)
            if col is None or col[1] in columns:
                raise RuntimeError("Invalid versioned YDB column")
            columns[col[1]] = col[2]
            if col[3]:
                nonnull.add(col[1])
        if name in tables or nonnull != set(keys) or not set(keys) <= columns.keys():
            raise RuntimeError("Invalid versioned YDB key")
        tables[name] = TableSpec(keys, columns, statement + ";")
    return hashlib.sha256(raw).hexdigest(), tables


@dataclass(frozen=True)
class SchemaVersion:
    version: int
    checksum: str
    tables: dict[str, TableSpec]


def load_versions() -> tuple[SchemaVersion, ...]:
    versions = []
    names: set[str] = set()
    for expected, (number, filename, checksum) in enumerate(MANIFEST, start=1):
        actual, tables = load_schema(SCHEMA_DIR / filename)
        if number != expected or actual != checksum or not tables or names.intersection(tables):
            raise RuntimeError("Invalid immutable YDB migration manifest")
        versions.append(SchemaVersion(number, checksum, tables))
        names.update(tables)
    return tuple(versions)


VERSIONS = load_versions()
VERSION = VERSIONS[-1].version
CHECKSUM = VERSIONS[-1].checksum
TABLES = {name: spec for version in VERSIONS for name, spec in version.tables.items()}


def ledger_prefix(rows: list[dict[str, Any]]) -> int:
    """Accept an exact contiguous prefix; unknown, gap, altered, null -> fail."""
    if len(rows) > VERSION:
        raise RuntimeError("Unknown YDB migration version")
    for row, expected in zip(rows, VERSIONS, strict=False):
        if (
            type(row["version"]) is not int or row["version"] != expected.version
            or row["checksum"] != expected.checksum or row["applied_at"] is None
        ):
            raise RuntimeError("YDB migration history mismatch")
    return len(rows)


def describe_exact(session: Any, database: str, table: str, settings: Any) -> None:
    spec = TABLES[table]
    entry = session.describe_table(f"{database}/{table}", settings)
    expected = {
        name: str(getattr(ydb.PrimitiveType, kind) if name in spec.keys else
                  ydb.OptionalType(getattr(ydb.PrimitiveType, kind)))
        for name, kind in spec.columns.items()
    }
    actual = {column.name: str(column.type) for column in entry.columns}
    if (
        tuple(entry.primary_key) != spec.keys
        or actual != expected
        or entry.indexes
        or getattr(entry, "ttl_settings", None) is not None
    ):
        emit_event(f"ydb.schema_mismatch.{table}", error_kind="schema_metadata_mismatch")
        raise RuntimeError("YDB schema mismatch")
