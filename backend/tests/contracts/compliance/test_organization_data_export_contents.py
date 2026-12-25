"""Every organization table column is classified for the self-serve data export.

The export reads tables from the live catalog, so a new table or column is
exported automatically. That is only safe if anything that looks like a
credential is withheld and anything that points at stored bytes is either
copied as an original file or explained as derived. This contract fails until
a new column of either kind is classified.
"""

from __future__ import annotations

import re
import uuid
from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import Table
from sqlmodel import SQLModel

import backend.models.registry  # noqa: F401 - registers every table
from backend.modules.tenants.data_export_contents import (
    CREDENTIAL_NAME,
    DERIVED_OBJECT_COLUMNS,
    FILE_SOURCES,
    REVIEWED_COLUMNS,
    SECRET_COLUMNS,
    SECRET_VALUE_REDACTIONS,
    TENANT_TABLE,
    json_value,
    withheld_columns,
)

pytestmark = pytest.mark.contract

OBJECT_COLUMN = re.compile(r"(blob_key|object_key|storage_key|storage_path|parquet_key)$")


def _organization_tables() -> list[Table]:
    return sorted(
        (
            table
            for table in SQLModel.metadata.tables.values()
            if "tenant_id" in table.columns or table.name == TENANT_TABLE
        ),
        key=lambda table: table.name,
    )


def test_every_credential_looking_column_is_withheld_or_reviewed() -> None:
    unclassified = []
    for table in _organization_tables():
        columns = tuple(table.columns.keys())
        withheld = set(withheld_columns(table.name, columns))
        for column in columns:
            if not CREDENTIAL_NAME.search(column) or column in REVIEWED_COLUMNS:
                continue
            if column not in SECRET_COLUMNS.get(table.name, frozenset()):
                unclassified.append(f"{table.name}.{column}")
            assert column in withheld, f"{table.name}.{column} would be exported"
    assert not unclassified, (
        "Classify these columns in SECRET_COLUMNS (never exported) or REVIEWED_COLUMNS "
        "(with why they grant no access):\n" + "\n".join(unclassified)
    )


def test_secret_columns_are_always_withheld_and_still_exist() -> None:
    tables = {table.name: table for table in SQLModel.metadata.tables.values()}
    for table_name, secrets in SECRET_COLUMNS.items():
        assert table_name in tables, f"SECRET_COLUMNS names a removed table {table_name}"
        columns = tuple(tables[table_name].columns.keys())
        missing = secrets - set(columns)
        assert not missing, f"SECRET_COLUMNS names removed columns {table_name}.{missing}"
        assert secrets <= set(withheld_columns(table_name, columns))
    for table_name, redactions in SECRET_VALUE_REDACTIONS.items():
        columns = set(tables[table_name].columns.keys())
        for value_column, flag_column in redactions.items():
            assert {value_column, flag_column} <= columns


def test_values_the_admin_api_never_returns_are_never_exported() -> None:
    """The SIEM header value is hidden even from administrators; the archive hides it too."""

    for table_name, column in (
        ("audit_destinations", "auth_header_value"),
        ("audit_destinations", "hmac_secret"),
        ("alert_channels", "auth_token_encrypted"),
        ("webhook_subscriptions", "secret"),
        ("tenant_secrets", "ciphertext"),
        ("api_keys", "key_hash"),
    ):
        assert column in withheld_columns(table_name, (column,)), f"{table_name}.{column}"


def test_new_key_columns_are_withheld_until_reviewed() -> None:
    for column in ("api_key", "aws_access_key", "signing_key", "sentry_dsn", "salt"):
        assert withheld_columns("future_table", (column,)) == (column,), column
    for column in ("origin_api_key_ids", "requested_by_api_key_id", "signing_key_fingerprint"):
        assert withheld_columns("future_table", (column,)) == (), column


def test_every_stored_object_column_is_exported_or_explained() -> None:
    sources = {f"{source.table}.{source.key_column}" for source in FILE_SOURCES}
    unclassified = []
    for table in _organization_tables():
        for column in table.columns.keys():
            name = f"{table.name}.{column}"
            if OBJECT_COLUMN.search(column) and name not in sources | set(DERIVED_OBJECT_COLUMNS):
                unclassified.append(name)
    assert not unclassified, (
        "Add these stored-object columns to FILE_SOURCES (copied into the archive) or "
        "DERIVED_OBJECT_COLUMNS (with why the bytes are not an original):\n"
        + "\n".join(unclassified)
    )
    tables = {table.name: table for table in SQLModel.metadata.tables.values()}
    for source in FILE_SOURCES:
        assert source.key_column in tables[source.table].columns, source


def test_json_values_are_lossless() -> None:
    identifier = uuid.uuid4()
    assert json_value(b"\x00\xff") == "AP8="
    assert json_value(Decimal("12345678901234567890.123456789")) == (
        "12345678901234567890.123456789"
    )
    assert json_value(identifier) == str(identifier)
    assert json_value(float("nan")) == "nan"
    assert json_value(timedelta(minutes=1, microseconds=5)) == 60.000005
    assert json_value({"nested": [Decimal("1.5"), b"a"]}) == {"nested": ["1.5", "YQ=="]}
