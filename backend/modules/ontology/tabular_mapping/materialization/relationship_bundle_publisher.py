"""Bounded publication of normalized relationship observations."""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable, Iterable, Iterator, Mapping
from typing import Any, cast

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_visibility import owned_namespace_ids_sql, same_scope_sql

_SCRATCH = "tabular_materialization_run_relationship_observations"
_CHUNK_SIZE = 5_000
_MANIFEST = "lodge_relationship_bundle_publish_manifest"


def lock_relationship_bundle_mappings(session: Session, mapping_ids: Iterable[uuid.UUID]) -> None:
    """Serialize bundle reconciliation across synchronous and queued writers."""
    for mapping_id in sorted(set(mapping_ids), key=str):
        session.execute(
            text(
                "SELECT pg_advisory_xact_lock(hashtextextended("
                "'lodge.relationship_bundle:' || CAST(:mapping_id AS text), 0))"
            ),
            {"mapping_id": mapping_id},
        )


def _chunk_bundle(row: Mapping[str, Any], chunk_ordinal: int) -> dict[str, Any]:
    base_bundle_id = row["bundle_id"]
    if not isinstance(base_bundle_id, uuid.UUID):
        base_bundle_id = uuid.UUID(str(base_bundle_id))
    bundle_id = (
        base_bundle_id if chunk_ordinal == 0 else uuid.uuid5(base_bundle_id, str(chunk_ordinal))
    )
    return {
        "branch_scope_id": row["branch_scope_id"],
        "bundle_id": bundle_id,
        "chunk_ordinal": chunk_ordinal,
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "tenant_id": row["tenant_id"],
        "project_id": row["project_id"],
        "project_branch_id": row["project_branch_id"],
        "mapping_id": row["mapping_id"],
        "projection_run_id": row["projection_run_id"],
        "relationship_projection_run_id": row["relationship_projection_run_id"],
        "source_entity_id": row["source_entity_id"],
        "row_key": row["row_key"],
        "relationship_ids": [],
        "target_entity_ids": [],
        "evidence_ids": [],
        "mapping_ordinals": [],
        "valid_from_values": [],
        "valid_to_values": [],
    }


def _append(bundle: dict[str, Any], row: Mapping[str, Any]) -> None:
    bundle["relationship_ids"].append(row["relationship_id"])
    bundle["target_entity_ids"].append(row["target_entity_id"])
    bundle["evidence_ids"].append(row["evidence_id"])
    bundle["mapping_ordinals"].append(row["mapping_ordinal"])
    bundle["valid_from_values"].append(row["valid_from"])
    bundle["valid_to_values"].append(row["valid_to"])


def iter_relationship_bundle_chunks(
    observations: Iterable[Mapping[str, Any]], *, chunk_size: int = _CHUNK_SIZE
) -> Iterator[dict[str, Any]]:
    """Yield deterministic bounded chunks while retaining every observation."""

    if chunk_size <= 0:
        raise ValueError("chunk_size must be positive")
    current_key: tuple[Any, Any, Any] | None = None
    bundle: dict[str, Any] | None = None
    chunk_ordinal = 0
    for row in observations:
        key = (row["branch_scope_id"], row["mapping_id"], row["row_key"])
        if key != current_key:
            if bundle is not None:
                yield bundle
            current_key = key
            chunk_ordinal = 0
            bundle = _chunk_bundle(row, chunk_ordinal)
        elif bundle is None or len(bundle["relationship_ids"]) >= chunk_size:
            assert bundle is not None
            yield bundle
            chunk_ordinal += 1
            bundle = _chunk_bundle(row, chunk_ordinal)
        assert bundle is not None
        _append(bundle, row)
    if bundle is not None:
        yield bundle


def _upsert_chunk_batch(session: Session, chunks: list[Mapping[str, Any]]) -> int:
    if not chunks:
        return 0
    payload = json.dumps(chunks, default=str, separators=(",", ":"))
    result = session.execute(
        text(
            """
            WITH bundles AS MATERIALIZED (
                SELECT * FROM jsonb_populate_recordset(
                    NULL::tabular_relationship_bundles,
                    CAST(:payload AS jsonb)
                )
            ), published AS (
                INSERT INTO tabular_relationship_bundles (
                    branch_scope_id, bundle_id, chunk_ordinal, created_at, updated_at,
                    tenant_id, project_id, project_branch_id, mapping_id,
                    projection_run_id, relationship_projection_run_id,
                    source_entity_id, row_key, relationship_ids, target_entity_ids,
                    evidence_ids, mapping_ordinals, valid_from_values, valid_to_values
                )
                SELECT branch_scope_id, bundle_id, chunk_ordinal, created_at, updated_at,
                       tenant_id, project_id, project_branch_id, mapping_id,
                       projection_run_id, relationship_projection_run_id,
                       source_entity_id, row_key, relationship_ids, target_entity_ids,
                       evidence_ids, mapping_ordinals, valid_from_values, valid_to_values
                FROM bundles
                ON CONFLICT (branch_scope_id, mapping_id, row_key, chunk_ordinal)
                DO UPDATE SET
                    bundle_id = EXCLUDED.bundle_id,
                    updated_at = EXCLUDED.updated_at,
                    projection_run_id = EXCLUDED.projection_run_id,
                    relationship_projection_run_id = EXCLUDED.relationship_projection_run_id,
                    source_entity_id = EXCLUDED.source_entity_id,
                    relationship_ids = EXCLUDED.relationship_ids,
                    target_entity_ids = EXCLUDED.target_entity_ids,
                    evidence_ids = EXCLUDED.evidence_ids,
                    mapping_ordinals = EXCLUDED.mapping_ordinals,
                    valid_from_values = EXCLUDED.valid_from_values,
                    valid_to_values = EXCLUDED.valid_to_values
                WHERE (
                    tabular_relationship_bundles.bundle_id,
                    tabular_relationship_bundles.source_entity_id,
                    tabular_relationship_bundles.projection_run_id,
                    tabular_relationship_bundles.relationship_projection_run_id,
                    tabular_relationship_bundles.relationship_ids,
                    tabular_relationship_bundles.target_entity_ids,
                    tabular_relationship_bundles.evidence_ids,
                    tabular_relationship_bundles.mapping_ordinals,
                    tabular_relationship_bundles.valid_from_values,
                    tabular_relationship_bundles.valid_to_values
                ) IS DISTINCT FROM (
                    EXCLUDED.bundle_id,
                    EXCLUDED.source_entity_id,
                    EXCLUDED.projection_run_id,
                    EXCLUDED.relationship_projection_run_id,
                    EXCLUDED.relationship_ids,
                    EXCLUDED.target_entity_ids,
                    EXCLUDED.evidence_ids,
                    EXCLUDED.mapping_ordinals,
                    EXCLUDED.valid_from_values,
                    EXCLUDED.valid_to_values
                )
                RETURNING 1
            )
            SELECT count(*) FROM published
            """
        ),
        {"payload": payload},
    ).scalar_one()
    return int(result or 0)


def _publish_manifest(
    session: Session,
    *,
    run_id: uuid.UUID,
    generation: uuid.UUID,
    mapping_id: uuid.UUID,
) -> int:
    # A caller may retry publication on the same transaction/session.  The
    # manifest is transaction-local, so replace any prior attempt rather than
    # making retries depend on a commit between calls.
    session.execute(text(f"DROP TABLE IF EXISTS pg_temp.{_MANIFEST}"))
    session.execute(
        text(
            f"""
            CREATE TEMP TABLE {_MANIFEST} (
                row_key text PRIMARY KEY,
                max_chunk integer NOT NULL,
                observation_count bigint NOT NULL
            ) ON COMMIT DROP
            """
        )
    )
    return int(
        session.execute(
            text(
                f"""
            WITH inserted AS (
            INSERT INTO {_MANIFEST} (row_key, max_chunk, observation_count)
            SELECT row_key, ((count(*) - 1) / :chunk_size)::integer, count(*)
            FROM {_SCRATCH}
            WHERE run_id = :run_id AND generation = :generation
              AND mapping_id = :mapping_id
            GROUP BY row_key
            RETURNING observation_count
            ) SELECT coalesce(sum(observation_count), 0) FROM inserted
            """
            ),
            {
                "run_id": run_id,
                "generation": generation,
                "mapping_id": mapping_id,
                "chunk_size": _CHUNK_SIZE,
            },
        ).scalar_one()
    )


def publish_relationship_observation_cursor(
    session: Session,
    cursor: Any,
    on_progress: Callable[[int], None],
) -> int:
    """Own a scalar observation cursor and write bounded, aligned chunks."""
    processed = 0
    changed = 0
    pending: list[Mapping[str, Any]] = []
    pending_observations = 0
    failure: BaseException | None = None
    try:
        rows = cast(Iterable[Mapping[str, Any]], cursor.mappings())
        for chunk in iter_relationship_bundle_chunks(rows, chunk_size=_CHUNK_SIZE):
            observation_count = len(chunk["relationship_ids"])
            if pending and pending_observations + observation_count > _CHUNK_SIZE:
                changed += _upsert_chunk_batch(session, pending)
                processed += pending_observations
                on_progress(processed)
                pending = []
                pending_observations = 0
            pending.append(chunk)
            pending_observations += observation_count
        changed += _upsert_chunk_batch(session, pending)
        processed += pending_observations
        on_progress(processed)
    except BaseException as exc:
        failure = exc
        raise
    finally:
        try:
            cursor.close()
        except BaseException as cleanup_error:
            if failure is None:
                raise
            failure.add_note(
                "relationship publication cursor cleanup also failed: "
                f"{type(cleanup_error).__name__}"
            )

    return changed


def finalize_relationship_bundle_observations(
    session: Session,
    *,
    run_id: uuid.UUID,
    generation: uuid.UUID,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    project_branch_id: uuid.UUID | None,
    mapping_id: uuid.UUID,
    progress_callback: Callable[[str, int | None, int | None], None] | None = None,
) -> int:
    """Publish complete bundles through bounded chunks in one transaction."""

    total_observations: int | None = None

    def probe(processed: int = 0) -> None:
        if progress_callback is not None:
            progress_callback(
                "projecting_relationships",
                processed if total_observations is not None else None,
                total_observations,
            )

    probe()
    lock_relationship_bundle_mappings(session, [mapping_id])
    total_observations = _publish_manifest(
        session, run_id=run_id, generation=generation, mapping_id=mapping_id
    )
    probe()
    cursor = session.execute(
        text(
            f"""
            SELECT branch_scope_id, bundle_id, created_at, updated_at, tenant_id,
                   project_id, project_branch_id, mapping_id, projection_run_id,
                   relationship_projection_run_id, source_entity_id, row_key,
                   relationship_id, target_entity_id, evidence_id, mapping_ordinal,
                   valid_from, valid_to
            FROM {_SCRATCH}
            WHERE run_id = :run_id AND generation = :generation
              AND mapping_id = :mapping_id
            ORDER BY branch_scope_id, mapping_id, row_key, mapping_ordinal,
                     relationship_id, target_entity_id, evidence_id
            """
        ).execution_options(stream_results=True, max_row_buffer=_CHUNK_SIZE),
        {"run_id": run_id, "generation": generation, "mapping_id": mapping_id},
    )
    changed = publish_relationship_observation_cursor(session, cursor, probe)

    obsolete = session.execute(
        text(
            f"""
            DELETE FROM tabular_relationship_bundles bundle
            USING {_MANIFEST} manifest
            -- The namespace set implies the label (Main's includes members').
            WHERE bundle.branch_scope_id = ANY({
                owned_namespace_ids_sql(project_branch_id, param="project_branch_id")
            })
              AND bundle.tenant_id IS NOT DISTINCT FROM :tenant_id
              AND bundle.project_id = :project_id
              AND bundle.mapping_id = :mapping_id
              AND bundle.row_key = manifest.row_key
              AND bundle.chunk_ordinal > manifest.max_chunk
            """
        ),
        {
            "tenant_id": tenant_id,
            "project_id": project_id,
            "project_branch_id": project_branch_id,
            "mapping_id": mapping_id,
        },
    )
    changed += max(getattr(obsolete, "rowcount", 0) or 0, 0)
    probe(total_observations)
    removed = session.execute(
        text(
            f"""
            DELETE FROM tabular_relationship_bundles bundle
            WHERE bundle.tenant_id IS NOT DISTINCT FROM :tenant_id
              AND bundle.project_id = :project_id
              AND {
                same_scope_sql(
                    "bundle.project_branch_id",
                    ":project_branch_id",
                    left_table="tabular_relationship_bundles",
                )
            }
              AND bundle.mapping_id = :mapping_id
              AND (
                    EXISTS (
                        SELECT 1 FROM tabular_materialization_run_entities active
                        WHERE active.run_id = :run_id
                          AND active.generation = :generation
                          AND active.row_key = bundle.row_key
                    )
                    OR EXISTS (
                        SELECT 1 FROM tabular_materialization_run_keys active
                        WHERE active.run_id = :run_id
                          AND active.generation = :generation
                          AND active.kind = 'entity_key'
                          AND active.key = bundle.row_key
                    )
              )
              AND NOT EXISTS (
                    SELECT 1 FROM {_SCRATCH} observed
                    WHERE observed.run_id = :run_id
                      AND observed.generation = :generation
                      AND observed.mapping_id = :mapping_id
                      AND observed.row_key = bundle.row_key
              )
            """
        ),
        {
            "run_id": run_id,
            "generation": generation,
            "tenant_id": tenant_id,
            "project_id": project_id,
            "project_branch_id": project_branch_id,
            "mapping_id": mapping_id,
        },
    )
    probe(total_observations)
    return changed + max(getattr(removed, "rowcount", 0) or 0, 0)


__all__ = [
    "finalize_relationship_bundle_observations",
    "iter_relationship_bundle_chunks",
]
