"""Bounded PostgreSQL staging for relationship-contribution active keys."""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterable, Iterator
from typing import TypeVar

from sqlalchemy import text
from sqlmodel import Session

_CHUNK_SIZE = 5_000
_TEMP_TABLE_NAME_RE = re.compile(r"^tmp_rcak_[0-9a-f]{32}(?:_[a-z]+)?$")
_T = TypeVar("_T")


def create_relationship_contribution_active_key_table(session: Session) -> str:
    """Create the transaction-local deduplicated key table."""

    table_name = f"tmp_rcak_{uuid.uuid4().hex}"
    session.execute(
        text(
            f"CREATE TEMPORARY TABLE {table_name} "
            "(contribution_key TEXT PRIMARY KEY) ON COMMIT DROP"
        )
    )
    return table_name


def stage_relationship_contribution_active_keys(
    session: Session,
    *,
    table_name: str,
    contribution_keys: Iterable[str],
) -> int:
    """Stage an arbitrary key stream with one temp-DDL setup."""

    table_name = validated_temp_table_name(table_name)
    if session.get_bind().dialect.name == "postgresql":
        return _insert_active_keys(
            session,
            table_name=table_name,
            contribution_keys=contribution_keys,
        )

    staged = 0
    for key_chunk in _chunks(contribution_keys, _CHUNK_SIZE):
        values = [{"contribution_key": str(key)} for key in key_chunk if str(key)]
        if not values:
            continue
        session.execute(
            text(
                f"INSERT INTO {table_name} (contribution_key) "
                "VALUES (:contribution_key) ON CONFLICT DO NOTHING"
            ),
            values,
        )
        staged += len(values)
    return staged


def drop_relationship_contribution_active_key_table(
    session: Session,
    *,
    table_name: str,
) -> None:
    table_name = validated_temp_table_name(table_name)
    session.execute(text(f"DROP TABLE IF EXISTS {table_name}"))


def validated_temp_table_name(table_name: str) -> str:
    if not _TEMP_TABLE_NAME_RE.fullmatch(table_name):
        raise ValueError(f"invalid relationship contribution temp table name: {table_name!r}")
    return table_name


def _insert_active_keys(
    session: Session,
    *,
    table_name: str,
    contribution_keys: Iterable[str],
) -> int:
    staged = 0
    for key_chunk in _chunks(contribution_keys, _CHUNK_SIZE):
        keys = [str(key) for key in key_chunk if str(key)]
        if not keys:
            continue
        session.execute(
            text(
                f"INSERT INTO {table_name} (contribution_key) "
                "SELECT DISTINCT contribution_key "
                "FROM unnest(CAST(:contribution_keys AS text[])) AS keys(contribution_key) "
                "ON CONFLICT DO NOTHING"
            ),
            {"contribution_keys": keys},
        )
        staged += len(keys)
    return staged


def _chunks(values: Iterable[_T], size: int) -> Iterator[list[_T]]:
    batch: list[_T] = []
    for value in values:
        batch.append(value)
        if len(batch) >= size:
            yield batch
            batch = []
    if batch:
        yield batch


__all__ = [
    "create_relationship_contribution_active_key_table",
    "drop_relationship_contribution_active_key_table",
    "stage_relationship_contribution_active_keys",
    "validated_temp_table_name",
]
