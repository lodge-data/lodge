"""Source loading helpers for entity profile materialization."""

from __future__ import annotations

import uuid
from collections import Counter
from datetime import datetime
from typing import Any

from sqlmodel import Session, col, select

from backend.core.ontology.branch_visibility import same_owner_clause
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_document_contributions import EntityDocumentContribution
from backend.models.knowledge.ontology_entity_contributions import OntologyEntityContribution
from backend.models.knowledge.ontology_property_provenance import OntologyPropertyProvenance
from backend.models.tables.tabular_ontology import EntityTabularContribution
from backend.modules.ontology.entity_ledger.kinds import LEDGER_KINDS
from backend.modules.ontology.entity_profiles.shared import (
    ACTIVE_PROVENANCE_STATUS,
    datetime_sort_key,
    max_datetime,
)
from backend.modules.ontology.entity_profiles.source_loader import (
    ProfileSourceRow,
    ProfileSources,
    chunk_profile_entity_ids,
    empty_profile_sources,
    fused_lightweight_sources,
)

__all__ = [
    "ProfileSourceRow",
    "ProfileSources",
    "all_source_rows",
    "chunk_profile_entity_ids",
    "combined_profile_sources",
    "empty_profile_sources",
    "latest_projection_run_id",
    "last_source_at",
    "profile_sources",
    "profile_sources_for_entities",
    "source_counts",
]


def profile_sources_for_entities(
    session: Session,
    entity_ids: list[uuid.UUID],
    *,
    lightweight: bool = False,
) -> dict[uuid.UUID, ProfileSources]:
    """Load profile evidence for a batch of entities.

    ``lightweight=True`` selects bare column Rows instead of hydrating full
    ORM objects. Bulk materialization re-reads tens of thousands of rows per
    batch that it wrote moments earlier, and ORM instance construction
    dominated the ``entity_profiles`` stage; Rows expose the same attributes
    for every read the deterministic pipeline performs.
    """

    def _load(model, query):
        return session.scalars(query).all()

    if not entity_ids:
        return {}
    if lightweight:
        return fused_lightweight_sources(session, entity_ids)
    sources_by_entity_id = {entity_id: empty_profile_sources() for entity_id in entity_ids}

    def _scoped(stmt, model, entity_column):
        return stmt.join(Entity, Entity.id == entity_column).where(
            col(model.tenant_id).is_not_distinct_from(col(Entity.tenant_id)),
            col(model.project_id) == col(Entity.project_id),
            same_owner_clause(model, Entity),
        )

    for property_row in _load(
        OntologyPropertyProvenance,
        _scoped(
            select(OntologyPropertyProvenance),
            OntologyPropertyProvenance,
            OntologyPropertyProvenance.entity_id,
        )
        .where(col(OntologyPropertyProvenance.entity_id).in_(entity_ids))
        .order_by(
            col(OntologyPropertyProvenance.entity_id).asc(),
            col(OntologyPropertyProvenance.property_name).asc(),
            col(OntologyPropertyProvenance.created_at).asc(),
            col(OntologyPropertyProvenance.id).asc(),
        ),
    ):
        entity_id = property_row.entity_id
        if entity_id is not None and entity_id in sources_by_entity_id:
            sources_by_entity_id[entity_id].property_rows.append(property_row)
    for tabular_row in _load(
        EntityTabularContribution,
        _scoped(
            select(EntityTabularContribution),
            EntityTabularContribution,
            EntityTabularContribution.entity_id,
        )
        .where(col(EntityTabularContribution.entity_id).in_(entity_ids))
        .order_by(
            col(EntityTabularContribution.entity_id).asc(),
            col(EntityTabularContribution.updated_at).asc(),
            col(EntityTabularContribution.id).asc(),
        ),
    ):
        entity_id = tabular_row.entity_id
        if entity_id is not None and entity_id in sources_by_entity_id:
            sources_by_entity_id[entity_id].tabular_rows.append(tabular_row)
    for document_row in _load(
        EntityDocumentContribution,
        _scoped(
            select(EntityDocumentContribution),
            EntityDocumentContribution,
            EntityDocumentContribution.entity_id,
        )
        .where(col(EntityDocumentContribution.entity_id).in_(entity_ids))
        .order_by(
            col(EntityDocumentContribution.entity_id).asc(),
            col(EntityDocumentContribution.updated_at).asc(),
            col(EntityDocumentContribution.id).asc(),
        ),
    ):
        entity_id = document_row.entity_id
        if entity_id is not None and entity_id in sources_by_entity_id:
            sources_by_entity_id[entity_id].document_rows.append(document_row)
    for source_row in _load(
        OntologyEntityContribution,
        _scoped(
            select(OntologyEntityContribution),
            OntologyEntityContribution,
            OntologyEntityContribution.canonical_entity_id,
        )
        .where(col(OntologyEntityContribution.canonical_entity_id).in_(entity_ids))
        # Ledgered edits are profile layers, not source evidence.
        .where(col(OntologyEntityContribution.source_asset_kind).not_in(LEDGER_KINDS))
        .order_by(
            col(OntologyEntityContribution.canonical_entity_id).asc(),
            col(OntologyEntityContribution.updated_at).asc(),
            col(OntologyEntityContribution.id).asc(),
        ),
    ):
        entity_id = source_row.canonical_entity_id
        if entity_id is not None and entity_id in sources_by_entity_id:
            sources_by_entity_id[entity_id].source_rows.append(source_row)
    return sources_by_entity_id


def combined_profile_sources(
    session: Session,
    entity_ids: list[uuid.UUID],
) -> ProfileSources:
    """Load profile evidence for every member of one canonical component."""

    sources_by_entity = profile_sources_for_entities(session, entity_ids)
    combined = empty_profile_sources()
    for entity_id in entity_ids:
        sources = sources_by_entity[entity_id]
        combined.property_rows.extend(sources.property_rows)
        combined.tabular_rows.extend(sources.tabular_rows)
        combined.document_rows.extend(sources.document_rows)
        combined.source_rows.extend(sources.source_rows)
    return combined


def _fused_lightweight_sources(
    session: Session, entity_ids: list[uuid.UUID]
) -> dict[uuid.UUID, ProfileSources]:
    """Load deterministic source columns with one UNION ALL round trip."""

    return fused_lightweight_sources(session, entity_ids)


def profile_sources(session: Session, entity: Entity) -> ProfileSources:
    property_rows = list(
        session.scalars(
            select(OntologyPropertyProvenance)
            .where(col(OntologyPropertyProvenance.entity_id) == entity.id)
            .order_by(
                col(OntologyPropertyProvenance.property_name).asc(),
                col(OntologyPropertyProvenance.created_at).asc(),
                col(OntologyPropertyProvenance.id).asc(),
            )
        ).all()
    )
    tabular_rows = list(
        session.scalars(
            select(EntityTabularContribution)
            .where(col(EntityTabularContribution.entity_id) == entity.id)
            .order_by(
                col(EntityTabularContribution.updated_at).asc(),
                col(EntityTabularContribution.id).asc(),
            )
        ).all()
    )
    document_rows = list(
        session.scalars(
            select(EntityDocumentContribution)
            .where(col(EntityDocumentContribution.entity_id) == entity.id)
            .order_by(
                col(EntityDocumentContribution.updated_at).asc(),
                col(EntityDocumentContribution.id).asc(),
            )
        ).all()
    )
    source_rows = list(
        session.scalars(
            select(OntologyEntityContribution)
            .where(col(OntologyEntityContribution.canonical_entity_id) == entity.id)
            .order_by(
                col(OntologyEntityContribution.updated_at).asc(),
                col(OntologyEntityContribution.id).asc(),
            )
        ).all()
    )
    return ProfileSources(
        property_rows=property_rows,
        tabular_rows=tabular_rows,
        document_rows=document_rows,
        source_rows=source_rows,
    )


def source_counts(sources: ProfileSources) -> dict[str, Any]:
    source_kinds = Counter(row.source_kind for row in sources.property_rows)
    source_kinds.update(row.source_asset_kind for row in sources.source_rows)
    projection_run_ids = {
        str(row.projection_run_id)
        for row in all_source_rows(sources)
        if row.projection_run_id is not None
    }
    return {
        "property_provenance": len(
            [row for row in sources.property_rows if row.status == ACTIVE_PROVENANCE_STATUS]
        ),
        "tabular_contributions": len(sources.tabular_rows),
        "document_contributions": len(sources.document_rows),
        "source_contributions": len(sources.source_rows),
        "source_kinds": dict(sorted(source_kinds.items())),
        "projection_runs": len(projection_run_ids),
    }


def last_source_at(entity: Entity, sources: ProfileSources) -> datetime | None:
    values: list[datetime | None] = [entity.updated_at]
    for row in all_source_rows(sources):
        values.append(row.updated_at or row.created_at)
    return max_datetime(values)


def latest_projection_run_id(sources: ProfileSources) -> uuid.UUID | None:
    rows = [row for row in all_source_rows(sources) if row.projection_run_id is not None]
    if not rows:
        return None
    rows.sort(
        key=lambda row: (
            datetime_sort_key(row.updated_at or row.created_at or datetime.min),
            str(row.id),
        ),
        reverse=True,
    )
    return rows[0].projection_run_id


def all_source_rows(sources: ProfileSources) -> tuple[ProfileSourceRow, ...]:
    return (
        *sources.property_rows,
        *sources.tabular_rows,
        *sources.document_rows,
        *sources.source_rows,
    )
