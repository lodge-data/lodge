"""Bounded row bundles for high-fanout tabular relationships."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_visibility import same_scope_sql
from backend.models.base import utcnow
from backend.modules.ontology.relationship_contributions.tabular_assertions import branch_scope_id
from backend.modules.ontology.tabular_mapping.materialization.affected_scope import AffectedRowScope

BUNDLE_NAMESPACE = uuid.UUID("37f4197c-d6f9-5d88-85e2-77b86686bd02")
EDGE_NAMESPACE = uuid.UUID("b787d8f5-f1c2-5d98-97a3-f066eab589e7")
EVIDENCE_NAMESPACE = uuid.UUID("f37a31b5-abfa-57b3-91e1-101839742f65")


def stable_bundled_relationship_id(
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    project_branch_id: uuid.UUID | None,
    from_entity_id: uuid.UUID,
    to_entity_id: uuid.UUID,
    relationship_type: str,
) -> uuid.UUID:
    """Return the canonical edge id used when no physical edge exists."""

    return uuid.uuid5(
        EDGE_NAMESPACE,
        ":".join(
            (
                str(tenant_id or ""),
                str(project_id),
                str(project_branch_id or "main"),
                str(from_entity_id),
                str(to_entity_id),
                relationship_type,
            )
        ),
    )


def bundled_relationship_evidence_identity(
    *,
    relationship_id: uuid.UUID,
    mapping_id: uuid.UUID,
    row_key: str,
    source_columns: Sequence[str],
) -> tuple[uuid.UUID, str]:
    """Return compact deterministic evidence identity for one observation."""

    evidence_id = uuid.uuid5(
        EVIDENCE_NAMESPACE,
        ":".join(
            (
                str(relationship_id),
                str(mapping_id),
                row_key,
                ",".join(str(column) for column in source_columns),
            )
        ),
    )
    return evidence_id, f"bundled:{evidence_id}"


def new_relationship_bundle_value(
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    project_branch_id: uuid.UUID | None,
    mapping_id: uuid.UUID,
    projection_run_id: uuid.UUID | None,
    relationship_projection_run_id: uuid.UUID | None,
    source_entity_id: uuid.UUID,
    row_key: str,
) -> dict[str, Any]:
    """Create the one mutable bundle accumulator for a source row."""

    scope_id = branch_scope_id(project_branch_id)
    now = utcnow()
    return {
        "branch_scope_id": scope_id,
        "bundle_id": uuid.uuid5(
            BUNDLE_NAMESPACE,
            f"{scope_id}:{mapping_id}:{row_key}",
        ),
        "created_at": now,
        "updated_at": now,
        "tenant_id": tenant_id,
        "project_id": project_id,
        "project_branch_id": project_branch_id,
        "mapping_id": mapping_id,
        "projection_run_id": projection_run_id,
        "relationship_projection_run_id": relationship_projection_run_id,
        "source_entity_id": source_entity_id,
        "row_key": row_key,
        "relationship_ids": [],
        "target_entity_ids": [],
        "evidence_ids": [],
        "mapping_ordinals": [],
        "valid_from_values": [],
        "valid_to_values": [],
    }


def append_relationship_bundle_observation(
    bundle: dict[str, Any],
    *,
    relationship_id: uuid.UUID,
    target_entity_id: uuid.UUID,
    evidence_id: uuid.UUID,
    mapping_ordinal: int,
    valid_from: datetime | None,
    valid_to: datetime | None,
) -> None:
    """Append parallel-array values for one exact mapped relationship cell."""

    bundle["relationship_ids"].append(relationship_id)
    bundle["target_entity_ids"].append(target_entity_id)
    bundle["evidence_ids"].append(evidence_id)
    bundle["mapping_ordinals"].append(mapping_ordinal)
    bundle["valid_from_values"].append(valid_from)
    bundle["valid_to_values"].append(valid_to)


Interval = tuple[datetime | None, datetime | None]


def merge_observation_intervals(current: Interval, observed: Interval) -> Interval:
    """Merge a repeated observation of one relationship.

    A dated repeat widens the interval; an undated repeat leaves a dated
    interval alone. This matches the per-row path, where only rows carrying
    an interval stamp or widen an edge.
    """

    if observed == (None, None):
        return current
    if current == (None, None):
        return observed
    current_from, current_to = current
    observed_from, observed_to = observed
    if observed_from is not None and (current_from is None or observed_from < current_from):
        current_from = observed_from
    if observed_to is not None and (current_to is None or observed_to > current_to):
        current_to = observed_to
    return current_from, current_to


def set_relationship_bundle_interval(
    bundle: dict[str, Any], *, index: int, interval: Interval
) -> None:
    bundle["valid_from_values"][index], bundle["valid_to_values"][index] = interval


_BUNDLE = "tabular_relationship_bundles"
RELATIONSHIP_BUNDLE_DELETE_PAGE_SIZE = 5_000


def persist_relationship_bundle_values(
    session: Session,
    values: Sequence[Mapping[str, Any]],
) -> int:
    """Persist exact relationship observations in bounded source-row chunks."""
    from backend.modules.ontology.tabular_mapping.materialization import relationship_bundle_direct

    if not values:
        return 0
    if session.get_bind().dialect.name != "postgresql":
        raise RuntimeError("relationship bundle persistence requires PostgreSQL")
    return relationship_bundle_direct.persist_direct_relationship_bundles(session, values)


def delete_stale_relationship_bundles(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    project_branch_id: uuid.UUID | None,
    mapping_id: uuid.UUID,
    active_row_keys: set[str],
    active_run_id: uuid.UUID | None = None,
    active_run_generation: uuid.UUID | None = None,
    phase_checkpoint: Callable[[], None] | None = None,
    page_size: int = RELATIONSHIP_BUNDLE_DELETE_PAGE_SIZE,
    affected_scope: AffectedRowScope | None = None,
) -> int:
    """Delete stale bundle observations in bounded, checkpointable pages.

    CTIDs are selected while locking the candidate rows, then consumed by the
    same statement.  A fresh ordered page is selected after every checkpoint;
    this avoids retaining a large result set or relying on CTIDs surviving a
    transaction boundary.
    """

    if page_size <= 0:
        raise ValueError("page_size must be positive")

    params: dict[str, Any] = {
        "tenant_id": tenant_id,
        "project_id": project_id,
        "project_branch_id": project_branch_id,
        "mapping_id": mapping_id,
    }
    active_filter = ""
    if active_run_id is not None:
        if active_run_generation is None:
            raise ValueError("run-backed active bundle rows require a scratch generation")
        params["active_run_id"] = active_run_id
        params["active_run_generation"] = active_run_generation
        active_filter = (
            "AND NOT EXISTS ("
            "SELECT 1 FROM tabular_materialization_run_entities active_entity "
            "WHERE active_entity.run_id = :active_run_id "
            "AND active_entity.generation = :active_run_generation "
            "AND active_entity.row_key = bundle.row_key "
            "UNION ALL "
            "SELECT 1 FROM tabular_materialization_run_keys active_key "
            "WHERE active_key.run_id = :active_run_id "
            "AND active_key.generation = :active_run_generation "
            "AND active_key.kind = 'entity_key' "
            "AND active_key.key = bundle.row_key)"
        )
    elif active_row_keys:
        params["active_row_keys"] = list(active_row_keys)
        active_filter = "AND NOT (bundle.row_key = ANY(CAST(:active_row_keys AS text[])))"
    if affected_scope is not None:
        active_filter += " AND " + affected_scope.sql("bundle.row_key")
        params.update(affected_scope.params())
    deleted_relationships = 0
    while True:
        deleted = session.execute(
            text(
                f"""
                WITH stale AS MATERIALIZED (
                    SELECT bundle.ctid
                    FROM tabular_relationship_bundles bundle
                    WHERE bundle.project_id = :project_id
                      AND bundle.tenant_id IS NOT DISTINCT FROM :tenant_id
                      AND {
                    same_scope_sql(
                        "bundle.project_branch_id",
                        ":project_branch_id",
                        left_table="tabular_relationship_bundles",
                    )
                }
                      AND bundle.mapping_id = :mapping_id
                      {active_filter}
                    ORDER BY bundle.ctid
                    FOR UPDATE OF bundle SKIP LOCKED
                    LIMIT :page_size
                )
                DELETE FROM tabular_relationship_bundles bundle
                USING stale
                WHERE bundle.ctid = stale.ctid
                RETURNING cardinality(bundle.relationship_ids)
                """
            ),
            {**params, "page_size": page_size},
        )
        page_relationship_counts = list(deleted.scalars())
        if not page_relationship_counts:
            return deleted_relationships
        deleted_relationships += sum(int(count or 0) for count in page_relationship_counts)
        session.flush()
        if phase_checkpoint is not None:
            phase_checkpoint()


__all__ = [
    "append_relationship_bundle_observation",
    "bundled_relationship_evidence_identity",
    "delete_stale_relationship_bundles",
    "RELATIONSHIP_BUNDLE_DELETE_PAGE_SIZE",
    "new_relationship_bundle_value",
    "persist_relationship_bundle_values",
    "stable_bundled_relationship_id",
]
