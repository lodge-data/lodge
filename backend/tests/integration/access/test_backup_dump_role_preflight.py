"""The backup preflight finds every table row-level security would hide from pg_dump."""

from __future__ import annotations

import secrets
import uuid
from collections.abc import Iterator

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine, make_url

import backend.core.ops.backup as backup_ops
from backend.core.security.sql_safety import quote_ident

pytestmark = pytest.mark.integration


@pytest.fixture
def dump_role(owner_engine: Engine, database_url: str) -> Iterator[tuple[str, str]]:
    """A non-superuser login owning one forced and one ordinary RLS table."""
    role = "lodge_backup_test_" + uuid.uuid4().hex[:12]
    password = secrets.token_urlsafe(24)
    with owner_engine.begin() as connection:
        connection.execute(
            text(f"CREATE ROLE {quote_ident(role)} LOGIN PASSWORD :password"),
            {"password": password},
        )
        connection.execute(
            text(f"CREATE SCHEMA {quote_ident(role)} AUTHORIZATION {quote_ident(role)}")
        )
        for table, force in (("forced_rows", True), ("policed_rows", False)):
            qualified = f"{quote_ident(role)}.{table}"
            connection.execute(text(f"CREATE TABLE {qualified} (id int)"))
            connection.execute(text(f"ALTER TABLE {qualified} OWNER TO {quote_ident(role)}"))
            connection.execute(text(f"ALTER TABLE {qualified} ENABLE ROW LEVEL SECURITY"))
            if force:
                connection.execute(text(f"ALTER TABLE {qualified} FORCE ROW LEVEL SECURITY"))
    url = make_url(database_url).set(username=role, password=password)
    try:
        yield (
            role,
            url.difference_update_query(["options", "role"]).render_as_string(hide_password=False),
        )
    finally:
        with owner_engine.begin() as connection:
            connection.execute(text(f"DROP SCHEMA {quote_ident(role)} CASCADE"))
            connection.execute(text(f"DROP ROLE {quote_ident(role)}"))


def test_owner_is_refused_on_its_forced_table_but_not_its_ordinary_one(
    dump_role: tuple[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    role, url = dump_role
    monkeypatch.setattr(backup_ops.settings, "backup_database_url", url)

    with pytest.raises(RuntimeError, match="BYPASSRLS") as refused:
        backup_ops._assert_dump_role_reads_every_row()

    assert f"{role}.forced_rows" in str(refused.value)
    assert f"{role}.policed_rows" not in str(refused.value)


def test_bypassrls_role_passes(
    dump_role: tuple[str, str], owner_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    role, url = dump_role
    with owner_engine.begin() as connection:
        connection.execute(text(f"ALTER ROLE {quote_ident(role)} BYPASSRLS"))
    monkeypatch.setattr(backup_ops.settings, "backup_database_url", url)

    backup_ops._assert_dump_role_reads_every_row()
