"""Versioned schema and exact metadata verification. No DDL at API startup."""

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import ydb

from studgroup_api.observability import emit_event

VERSION = 1
SCHEMA_FILE = Path(__file__).parent / "ydb_migrations" / "0001_registration_identity.yql"


@dataclass(frozen=True)
class TableSpec:
    key: str
    columns: dict[str, str]
    ddl: str


def load_schema() -> tuple[str, dict[str, TableSpec]]:
    raw = SCHEMA_FILE.read_bytes()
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
        key = ""
        nonnull: set[str] = set()
        for line in body.strip().split(","):
            part = line.strip()
            pk = re.fullmatch(r"PRIMARY KEY \(([a-z_]+)\)", part)
            if pk:
                key = pk[1]
                continue
            col = re.fullmatch(r"([a-z_]+) (Utf8|Uint32|Uint64|String|Timestamp)( NOT NULL)?", part)
            if col is None or col[1] in columns:
                raise RuntimeError("Invalid versioned YDB column")
            columns[col[1]] = col[2]
            if col[3]:
                nonnull.add(col[1])
        if name in tables or nonnull != {key} or key not in columns:
            raise RuntimeError("Invalid versioned YDB key")
        tables[name] = TableSpec(key, columns, statement + ";")
    return hashlib.sha256(raw).hexdigest(), tables


CHECKSUM, TABLES = load_schema()


def describe_exact(session: Any, database: str, table: str, settings: Any) -> None:
    spec = TABLES[table]
    entry = session.describe_table(f"{database}/{table}", settings)
    expected = {
        name: str(getattr(ydb.PrimitiveType, kind) if name == spec.key else
                  ydb.OptionalType(getattr(ydb.PrimitiveType, kind)))
        for name, kind in spec.columns.items()
    }
    actual = {column.name: str(column.type) for column in entry.columns}
    if (
        list(entry.primary_key) != [spec.key]
        or actual != expected
        or entry.indexes
        or getattr(entry, "ttl_settings", None) is not None
    ):
        emit_event(f"ydb.schema_mismatch.{table}", error_kind="schema_metadata_mismatch")
        raise RuntimeError("YDB schema mismatch")
