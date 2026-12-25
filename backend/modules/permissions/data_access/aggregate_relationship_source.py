"""Exact Main relationship revisions for worker-owned benchmark scans."""

import uuid
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_visibility import same_scope_sql
from backend.modules.permissions.data_access.aggregate_privacy import DisclosureRefused
from backend.workers.access_context import require_system_access


def relationship_source(
    session: Session, project: uuid.UUID, identifier: uuid.UUID, *, lock: bool
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Freeze physical or bundled data and each observation's source revision.

    Canonical relationship selection resolves Main's ownership and bundle
    precedence. Locks cover bundles and the mapping, projection and published
    source contributions that determine their values, so validation retains the
    same exact revision until publication commits.
    """
    require_system_access()
    if lock:
        session.execute(
            text(
                "SELECT 1 FROM entity_relationships WHERE project_id=:p AND id=:id FOR SHARE NOWAIT"
            ),
            {"p": project, "id": identifier},
        )
        session.execute(
            text(
                "SELECT 1 FROM tabular_relationship_bundles b "
                "WHERE b.project_id=:p AND b.relationship_ids @> ARRAY[CAST(:id AS uuid)] "
                "ORDER BY b.branch_scope_id,b.bundle_id FOR SHARE OF b NOWAIT"
            ),
            {"p": project, "id": identifier},
        )
        for table, predicate in (
            ("tabular_ontology_mappings", "t.id=b.mapping_id"),
            ("ontology_projection_runs", "t.id=b.relationship_projection_run_id"),
            (
                "entity_tabular_contributions",
                "t.mapping_id=b.mapping_id "
                "AND t.entity_id=b.source_entity_id AND t.row_key=b.row_key "
                "AND t.relationship_id IS NULL "
                "AND "
                + same_scope_sql(
                    "t.project_branch_id",
                    "b.project_branch_id",
                    left_table="entity_tabular_contributions",
                    right_table="tabular_relationship_bundles",
                ),
            ),
        ):
            session.execute(
                text(
                    f"SELECT 1 FROM {table} t WHERE t.project_id=:p AND EXISTS "
                    "(SELECT 1 FROM tabular_relationship_bundles b WHERE b.project_id=:p "
                    "AND b.relationship_ids @> ARRAY[CAST(:id AS uuid)] "
                    f"AND {predicate}) ORDER BY t.id FOR SHARE OF t NOWAIT"
                ),
                {"p": project, "id": identifier},
            )
    params = {"p": project, "id": identifier}
    record = session.scalar(
        text("SELECT lodge_private.aggregate_relationship_record(:p,:id)"), params
    )
    if record is None:
        raise DisclosureRefused("A benchmark source is no longer available")
    observations = session.scalar(
        text("SELECT lodge_private.aggregate_relationship_bundles(:p,:id)"), params
    )
    return record, observations
