"""Physical delta writer for tabular entity evidence rows."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any, cast

from sqlalchemy import text
from sqlmodel import Session

from backend.core.io.postgres_staging import (
    clear_reusable_copy_stage,
    replace_reusable_copy_stage,
)
from backend.models.tables.tabular_ontology import EntityTabularContribution

_INSERT_CHUNK_SIZE = 20_000
_STAGE_TABLE = "tmp_entity_tabular_contribution_values"
_INSERT_COLUMNS = tuple(
    column.name for column in cast(Any, EntityTabularContribution).__table__.columns
)
_VOLATILE_COLUMNS = frozenset(
    {
        "created_at",
        "updated_at",
        "materialization_run_id",
        "projection_run_id",
        "source_materialization_id",
        "source_locator",
    }
)
_STABLE_COLUMNS = tuple(
    column for column in _INSERT_COLUMNS if column not in _VOLATILE_COLUMNS and column != "id"
)
_JSON_COLUMNS = frozenset({"source_columns", "identity_values", "source_locator", "output_locator"})


def persist_entity_tabular_contribution_values(
    session: Session,
    values: list[dict[str, Any]],
) -> None:
    """Insert changed evidence and leave physically identical tuples untouched.

    Source transaction equality cannot certify output equality: mapping repairs
    and incomplete earlier writes can change evidence within the same source.
    A newly consumed source transaction is changed evidence even when its values
    match, so source navigation remains pinned to the snapshot actually read.
    """
    if not values:
        return
    if session.get_bind().dialect.name == "postgresql":
        columns = ", ".join(_INSERT_COLUMNS)
        assignments = ", ".join(
            f"{column} = excluded.{column}"
            for column in _INSERT_COLUMNS
            if column not in {"id", "created_at"}
        )
        stored_values = ", ".join(
            f"entity_tabular_contributions.{column}" for column in _STABLE_COLUMNS
        )
        incoming_values = ", ".join(f"excluded.{column}" for column in _STABLE_COLUMNS)
        statement = text(
            f"""
            INSERT INTO entity_tabular_contributions ({columns})
            SELECT {columns}
            FROM {_STAGE_TABLE}
            ON CONFLICT (id) DO UPDATE SET {assignments}
            WHERE ({stored_values}) IS DISTINCT FROM ({incoming_values})
            """
        )
        for chunk in _chunks(values, _INSERT_CHUNK_SIZE):
            replace_reusable_copy_stage(
                session,
                stage_table=_STAGE_TABLE,
                like_table="entity_tabular_contributions",
                column_names=_INSERT_COLUMNS,
                rows=chunk,
                json_columns=_JSON_COLUMNS,
            )
            session.execute(statement)
        clear_reusable_copy_stage(session, _STAGE_TABLE)
        return
    for chunk in _chunks(values, _INSERT_CHUNK_SIZE):
        for value in chunk:
            existing = session.get(EntityTabularContribution, value["id"])
            if existing is None:
                session.add(EntityTabularContribution.model_validate(value))
                continue
            if any(getattr(existing, column) != value[column] for column in _STABLE_COLUMNS):
                for column in _INSERT_COLUMNS:
                    if column not in {"id", "created_at"}:
                        setattr(existing, column, value[column])


def _chunks(values: Iterable[dict[str, Any]], size: int) -> Iterable[list[dict[str, Any]]]:
    # A repeated evidence ID must observe the preceding write: simply keeping
    # its last payload changes the volatile-field/no-op semantics. Split only
    # at repeated IDs, preserving order without invalid multi-row upserts.
    batch: list[dict[str, Any]] = []
    seen: set[Any] = set()
    for value in values:
        if batch and (len(batch) >= size or value["id"] in seen):
            yield batch
            batch = []
            seen.clear()
        batch.append(value)
        seen.add(value["id"])
    if batch:
        yield batch


__all__ = ["persist_entity_tabular_contribution_values"]
