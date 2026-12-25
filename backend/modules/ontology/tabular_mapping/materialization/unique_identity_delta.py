"""Certified single-observation baselines and exact locator-reduced inputs."""

from __future__ import annotations

from typing import Any

import pyarrow as pa
from sqlalchemy import text
from sqlmodel import Session

_VERSION = 1


def certified_unique_source(run: Any) -> bool:
    certificate = (getattr(run, "execution_options", None) or {}).get("identity_certificate") or {}
    return (
        isinstance(certificate, dict)
        and certificate.get("version") == _VERSION
        and certificate.get("source_transaction_id") == str(run.source_transaction_id)
        and certificate.get("unique_matching_identities") is True
    )


def record_identity_certificate(
    session: Session, run: Any, validation: Any, result: Any, source_observations: int | None = None
) -> None:
    """Use existing canonical row keys; never infer source uniqueness after reduction.

    Native reducers retain their actual pre-reduction observation count.
    Reduced output counts alone never establish this certificate.
    """
    plan = (run.execution_options or {}).get("input_delta") or {}
    original_count = result.row_count if validation.aggregation == "row_per_entity" else None
    if validation.aggregation in {"row_per_entity", "latest_per_identity", "time_series"}:
        original_count = source_observations if source_observations is not None else original_count
        if original_count is None:
            from backend.models.tables.tabular_ontology import (
                TabularMaterializationPreparationCursor,
            )

            preparation = (run.execution_options or {}).get("identity_preparation") or {}
            cursor = session.get(TabularMaterializationPreparationCursor, run.id)
            if (
                isinstance(preparation, dict)
                and cursor is not None
                and cursor.preparation_complete
                and preparation.get("generation") == str(cursor.generation)
                and preparation.get("source_transaction_id") == str(run.source_transaction_id)
            ):
                original_count = preparation.get("source_observations")
    eligible = (
        isinstance(original_count, int)
        and original_count >= 0
        and result.scratch is not None
        and result.failure_count == 0
        and (plan.get("selection_mode") == "full" or plan.get("unique_baseline") is True)
    )
    unique = False
    if eligible:
        scratch = result.scratch
        count = session.execute(
            text("""
                SELECT count(DISTINCT row_key)
                FROM tabular_materialization_run_entities
                WHERE run_id=:run_id AND generation=:generation
            """),
            {"run_id": scratch.run_id, "generation": scratch.generation},
        ).scalar_one()
        unique = count == original_count
    run.execution_options = {
        **(run.execution_options or {}),
        "identity_certificate": {
            "version": _VERSION,
            "source_transaction_id": str(run.source_transaction_id),
            "unique_matching_identities": unique,
        },
    }


def collect_direct_delta(
    changes: Any, selected: Any, validation: Any, row_key: Any, prior_exists: Any
) -> bool:
    """Select net live inserts only when no affected baseline observation survives.

    Physical locators distinguish a baseline deletion from an intermediate
    insert deleted later. The caller has already certified baseline uniqueness.
    Rows remain Arrow-typed by replaying the retained change batches.
    """
    db = selected.db
    db.executescript(
        "CREATE TABLE delta_live(file TEXT,pos INTEGER,PRIMARY KEY(file,pos)) WITHOUT ROWID;"
        "CREATE TABLE delta_inserted(file TEXT,pos INTEGER,PRIMARY KEY(file,pos)) WITHOUT ROWID;"
        "CREATE TABLE baseline_deleted(key TEXT PRIMARY KEY) WITHOUT ROWID;"
    )
    for batch in changes.iter_batches():
        selected.check()
        for row, (file_id, position) in zip(batch.rows, batch.locators, strict=True):
            locator = (str(file_id), position)
            if batch.operation == "insert":
                db.execute("INSERT INTO delta_inserted VALUES (?,?)", locator)
                db.execute("INSERT INTO delta_live VALUES (?,?)", locator)
            else:
                inserted = db.execute(
                    "SELECT 1 FROM delta_inserted WHERE file=? AND pos=?", locator
                ).fetchone()
                db.execute("DELETE FROM delta_live WHERE file=? AND pos=?", locator)
                if not inserted and validation.row_matches(row):
                    key = row_key(row)
                    if key is None:
                        return False
                    db.execute("INSERT OR IGNORE INTO baseline_deleted VALUES (?)", (key,))
        db.commit()
        selected._check_capacity()
    cursor = db.execute(
        "SELECT key FROM affected EXCEPT SELECT key FROM baseline_deleted ORDER BY key"
    )
    try:
        while keys := cursor.fetchmany(500):
            selected.check()
            if prior_exists([key[0] for key in keys]):
                return False
    finally:
        cursor.close()
    for batch in changes.iter_batches():
        selected.check()
        if batch.operation != "insert":
            continue
        rows = [
            row
            for row, (file_id, position) in zip(batch.rows, batch.locators, strict=True)
            if validation.row_matches(row)
            and db.execute(
                "SELECT 1 FROM delta_live WHERE file=? AND pos=?", (str(file_id), position)
            ).fetchone()
        ]
        if rows:
            selected.append(pa.Table.from_pylist(rows, schema=changes.arrow_schema))
    return True
