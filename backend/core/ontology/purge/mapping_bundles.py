"""Count and remove mapping-owned bundles, including orphaned bundle rows."""

import uuid
from collections.abc import Callable

from sqlalchemy import func
from sqlmodel import Session, col, select

from backend.core.ontology.branch_visibility import owned_by_clause
from backend.models.knowledge.tabular_relationship_bundles import TabularRelationshipBundle
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.tabular_mapping.materialization.relationship_bundles import (
    delete_stale_relationship_bundles,
)


def count_mapping_bundles(session: Session, mapping: TabularOntologyMapping) -> int:
    return int(
        session.scalar(
            select(func.count())
            .select_from(TabularRelationshipBundle)
            .where(
                col(TabularRelationshipBundle.mapping_id) == mapping.id,
                col(TabularRelationshipBundle.project_id) == mapping.project_id,
                col(TabularRelationshipBundle.tenant_id).is_not_distinct_from(mapping.tenant_id),
                owned_by_clause(TabularRelationshipBundle, mapping.project_branch_id),
            )
        )
        or 0
    )


def mapping_bundle_relationship_ids(
    session: Session, mapping: TabularOntologyMapping
) -> list[uuid.UUID]:
    """The relationship ids the mapping's bundles hold, as the access guard sees them."""
    return list(
        session.scalars(
            select(func.unnest(TabularRelationshipBundle.relationship_ids))
            .where(
                col(TabularRelationshipBundle.mapping_id) == mapping.id,
                col(TabularRelationshipBundle.project_id) == mapping.project_id,
                col(TabularRelationshipBundle.tenant_id).is_not_distinct_from(mapping.tenant_id),
                owned_by_clause(TabularRelationshipBundle, mapping.project_branch_id),
            )
            .distinct()
        )
    )


def purge_mapping_bundles(
    session: Session,
    mapping: TabularOntologyMapping,
    *,
    checkpoint: Callable[[], None],
) -> None:
    delete_stale_relationship_bundles(
        session,
        tenant_id=mapping.tenant_id,
        project_id=mapping.project_id,
        project_branch_id=mapping.project_branch_id,
        mapping_id=mapping.id,
        active_row_keys=set(),
        phase_checkpoint=checkpoint,
    )
    if count_mapping_bundles(session, mapping):
        raise RuntimeError(
            "Mapping bundles remain locked; retry the purge after their writer exits"
        )
