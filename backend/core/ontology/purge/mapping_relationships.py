"""Which relationships a mapping produced, and which of them stand without it.

Shared by the full mapping purge and the links-only purge so both answer
"is this mapping the sole contributor of this relationship?" the same way.
A relationship's support can live in five places: a physical row whose
projector is the mapping, a legacy relationship contribution row, a
relationship-level tabular contribution, a compact assertion hanging off an
entity-level tabular contribution, and a row-bundled observation. The logical
union of the last four is the ``ontology_relationship_evidence`` view.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import or_, text
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ontology.branch_visibility import same_scope_sql
from backend.core.ontology.purge.statements import id_in, tenant_filter, tenant_ids, tenant_rows
from backend.models.knowledge.entities import EntityRelationship
from backend.models.knowledge.entity_document_contributions import EntityDocumentContribution
from backend.models.knowledge.ontology_relationship_contributions import (
    OntologyRelationshipContribution,
)
from backend.models.knowledge.tabular_relationship_assertions import (
    TabularRelationshipAssertion,
)
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMapping,
)
from backend.modules.ontology.projection_registry.deterministic_relationships import (
    SEMANTIC_FACT_LIFT_PROJECTOR_KEY,
    tabular_relationship_projector_id,
)

# Relationship evidence rows share the purge target's branch owner.
_EVIDENCE_IN_SCOPE = same_scope_sql(
    "project_branch_id", ":project_branch_id", left_table="ontology_relationship_evidence"
)


@dataclass(frozen=True)
class MappingRelationshipProjectors:
    """The projector ids a mapping writes relationships under."""

    relationship: str
    semantic_prefix: str

    @classmethod
    def for_mapping(cls, mapping: TabularOntologyMapping) -> "MappingRelationshipProjectors":
        return cls(
            relationship=tabular_relationship_projector_id(mapping.id),
            semantic_prefix=f"{SEMANTIC_FACT_LIFT_PROJECTOR_KEY}:{mapping.id}:",
        )

    @property
    def semantic_pattern(self) -> str:
        return f"{self.semantic_prefix}%"


@dataclass(frozen=True)
class MappingRelationshipOutputs:
    """Every relationship this mapping supports and the rows recording that."""

    contribution_ids: list[uuid.UUID]
    candidate_ids: set[uuid.UUID]
    logical_contribution_count: int


def collect_mapping_relationship_outputs(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
    tenant_id: uuid.UUID | None,
    tabular_relationship_ids: set[uuid.UUID],
) -> MappingRelationshipOutputs:
    """Find the relationships ``mapping`` contributes to.

    ``tabular_relationship_ids`` are the relationship ids on the mapping's
    own ``entity_tabular_contributions`` rows, which the caller has already
    read for other reasons.
    """

    project_id = mapping.project_id
    projectors = MappingRelationshipProjectors.for_mapping(mapping)
    contribution_rows = tenant_rows(
        session,
        select(
            OntologyRelationshipContribution.id,
            OntologyRelationshipContribution.relationship_id,
        ).where(
            col(OntologyRelationshipContribution.project_id) == project_id,
            or_(
                col(OntologyRelationshipContribution.projector_id) == projectors.relationship,
                col(OntologyRelationshipContribution.projector_id).like(
                    projectors.semantic_pattern
                ),
            ),
        ),
        OntologyRelationshipContribution,
        tenant_id,
    )
    compact_relationship_ids = set(
        session.scalars(
            select(TabularRelationshipAssertion.relationship_id)
            .join(
                EntityTabularContribution,
                col(EntityTabularContribution.id)
                == TabularRelationshipAssertion.entity_tabular_contribution_id,
            )
            .where(
                col(EntityTabularContribution.project_id) == project_id,
                col(EntityTabularContribution.mapping_id) == mapping.id,
            )
        ).all()
    )
    logical_contribution_count = int(
        session.scalar(
            text(
                f"""
                SELECT count(*)::bigint
                FROM ontology_relationship_evidence
                WHERE project_id = :project_id
                  AND tenant_id IS NOT DISTINCT FROM :tenant_id
                  AND {_EVIDENCE_IN_SCOPE}
                  AND (
                    projector_id = :relationship_projector
                    OR projector_id LIKE :semantic_pattern
                  )
                """
            ),
            {
                "project_id": project_id,
                "tenant_id": tenant_id,
                "project_branch_id": current_project_branch_id(),
                "relationship_projector": projectors.relationship,
                "semantic_pattern": projectors.semantic_pattern,
            },
        )
        or 0
    )
    candidate_ids = set(tabular_relationship_ids)
    candidate_ids.update(
        row.relationship_id for row in contribution_rows if row.relationship_id is not None
    )
    candidate_ids.update(compact_relationship_ids)
    candidate_ids.update(
        tenant_ids(
            session,
            select(EntityRelationship.id).where(
                col(EntityRelationship.project_id) == project_id,
                or_(
                    col(EntityRelationship.projector_id) == projectors.relationship,
                    col(EntityRelationship.projector_id).like(projectors.semantic_pattern),
                ),
            ),
            EntityRelationship,
            tenant_id,
        )
    )
    return MappingRelationshipOutputs(
        contribution_ids=[row.id for row in contribution_rows],
        candidate_ids=candidate_ids,
        logical_contribution_count=logical_contribution_count,
    )


def relationships_supported_elsewhere(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
    tenant_id: uuid.UUID | None,
    relationship_ids: set[uuid.UUID],
) -> set[uuid.UUID]:
    """The subset of ``relationship_ids`` some other source also supports."""

    if not relationship_ids:
        return set()
    projectors = MappingRelationshipProjectors.for_mapping(mapping)
    supported: set[uuid.UUID] = set()
    supported.update(
        tenant_ids(
            session,
            select(EntityDocumentContribution.relationship_id).where(
                id_in(col(EntityDocumentContribution.relationship_id), relationship_ids),
                col(EntityDocumentContribution.relationship_id).is_not(None),
            ),
            EntityDocumentContribution,
            tenant_id,
        )
    )
    compact_support_stmt = (
        select(TabularRelationshipAssertion.relationship_id)
        .join(
            EntityTabularContribution,
            col(EntityTabularContribution.id)
            == TabularRelationshipAssertion.entity_tabular_contribution_id,
        )
        .where(
            id_in(col(TabularRelationshipAssertion.relationship_id), relationship_ids),
            col(EntityTabularContribution.mapping_id) != mapping.id,
        )
    )
    supported.update(
        session.scalars(
            tenant_filter(compact_support_stmt, EntityTabularContribution, tenant_id)
        ).all()
    )
    supported.update(
        tenant_ids(
            session,
            select(EntityTabularContribution.relationship_id).where(
                id_in(col(EntityTabularContribution.relationship_id), relationship_ids),
                col(EntityTabularContribution.relationship_id).is_not(None),
                col(EntityTabularContribution.mapping_id) != mapping.id,
            ),
            EntityTabularContribution,
            tenant_id,
        )
    )
    supported.update(
        tenant_ids(
            session,
            select(OntologyRelationshipContribution.relationship_id).where(
                id_in(col(OntologyRelationshipContribution.relationship_id), relationship_ids),
                col(OntologyRelationshipContribution.relationship_id).is_not(None),
                or_(
                    col(OntologyRelationshipContribution.projector_id).is_(None),
                    (col(OntologyRelationshipContribution.projector_id) != projectors.relationship)
                    & ~col(OntologyRelationshipContribution.projector_id).like(
                        projectors.semantic_pattern
                    ),
                ),
            ),
            OntologyRelationshipContribution,
            tenant_id,
        )
    )
    return supported


__all__ = [
    "MappingRelationshipOutputs",
    "MappingRelationshipProjectors",
    "collect_mapping_relationship_outputs",
    "relationships_supported_elsewhere",
]
