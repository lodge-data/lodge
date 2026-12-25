"""Bulk source loading primitives for entity profile materialization."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Iterable, TypeAlias

from sqlalchemy import DateTime, Float, Integer, String, cast, literal, literal_column, union_all
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlmodel import Session, col, select

from backend.core.ontology.branch_visibility import same_owner_clause
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_document_contributions import EntityDocumentContribution
from backend.models.knowledge.ontology_entity_contributions import OntologyEntityContribution
from backend.models.knowledge.ontology_property_provenance import OntologyPropertyProvenance
from backend.models.tables.tabular_ontology import EntityTabularContribution
from backend.modules.ontology.entity_ledger.kinds import LEDGER_KINDS
from backend.modules.ontology.entity_profiles.shared import PROFILE_BULK_BATCH_SIZE

ProfileSourceRow: TypeAlias = (
    OntologyPropertyProvenance
    | EntityTabularContribution
    | EntityDocumentContribution
    | OntologyEntityContribution
)


@dataclass(frozen=True)
class ProfileSources:
    property_rows: list[OntologyPropertyProvenance]
    tabular_rows: list[EntityTabularContribution]
    document_rows: list[EntityDocumentContribution]
    source_rows: list[OntologyEntityContribution]


def empty_profile_sources() -> ProfileSources:
    return ProfileSources(
        property_rows=[],
        tabular_rows=[],
        document_rows=[],
        source_rows=[],
    )


def chunk_profile_entity_ids(
    entity_ids: list[uuid.UUID],
) -> Iterable[list[uuid.UUID]]:
    for index in range(0, len(entity_ids), PROFILE_BULK_BATCH_SIZE):
        yield entity_ids[index : index + PROFILE_BULK_BATCH_SIZE]


# Deterministic profile generation only reads these columns. The summary path
# deliberately uses the full ORM loader, because it needs additional fields.
_LIGHTWEIGHT_COLUMNS_BY_MODEL = {
    OntologyPropertyProvenance: (
        "id",
        "entity_id",
        "property_name",
        "value_fingerprint",
        "value_type",
        "source_kind",
        "source_id",
        "status",
        "confidence",
        "created_at",
        "updated_at",
        "projection_run_id",
    ),
    EntityTabularContribution: (
        "id",
        "entity_id",
        "mapping_id",
        "row_key",
        "created_at",
        "updated_at",
        "projection_run_id",
    ),
    EntityDocumentContribution: (
        "id",
        "entity_id",
        "document_id",
        "mention_count",
        "created_at",
        "updated_at",
        "projection_run_id",
    ),
    OntologyEntityContribution: (
        "id",
        "canonical_entity_id",
        "source_asset_kind",
        "source_asset_id",
        "contribution_key",
        "status",
        "created_at",
        "updated_at",
        "projection_run_id",
    ),
}


def fused_lightweight_sources(
    session: Session, entity_ids: list[uuid.UUID]
) -> dict[uuid.UUID, ProfileSources]:
    """Load deterministic source columns with one UNION ALL round trip."""

    null_text = cast(literal(None), String())
    # PostgreSQL cannot UNION a VARCHAR NULL arm with UUID source-id arms.
    null_uuid = cast(literal(None), PG_UUID(as_uuid=True))
    null_float = cast(literal(None), Float())
    null_int = cast(literal(None), Integer())
    null_dt = cast(literal(None), DateTime())

    def scoped(stmt, model, entity_column):
        return stmt.join(Entity, Entity.id == entity_column).where(
            col(model.tenant_id).is_not_distinct_from(col(Entity.tenant_id)),
            col(model.project_id) == col(Entity.project_id),
            same_owner_clause(model, Entity),
        )

    def shape(
        kind,
        model,
        entity_col,
        name,
        value_fp,
        source_kind,
        source_id,
        status,
        confidence,
        created_at,
        updated_at,
        projection_run_id,
        mention_count,
        contribution_key,
    ):
        # Provenance sorts by property/name + created_at; contribution tables
        # sort by updated_at. A shared timestamp sort changes fingerprints.
        sort_name = col(name) if kind == "property" else null_text
        sort_created = col(created_at) if kind == "property" else null_dt
        sort_updated = col(updated_at) if kind != "property" else null_dt
        return select(
            literal(kind),
            col(model.id),
            col(entity_col),
            col(name) if name else null_text,
            col(value_fp) if value_fp else null_text,
            col(source_kind) if source_kind else null_text,
            col(source_id) if source_id else null_uuid,
            col(status) if status else null_text,
            col(confidence) if confidence else null_float,
            col(created_at) if created_at else null_dt,
            col(updated_at),
            col(projection_run_id) if projection_run_id else null_uuid,
            col(mention_count) if mention_count else null_int,
            col(contribution_key) if contribution_key else null_text,
            sort_name,
            sort_created,
            sort_updated,
        )

    statements = [
        shape(
            "property",
            OntologyPropertyProvenance,
            OntologyPropertyProvenance.entity_id,
            OntologyPropertyProvenance.property_name,
            OntologyPropertyProvenance.value_fingerprint,
            OntologyPropertyProvenance.source_kind,
            OntologyPropertyProvenance.source_id,
            OntologyPropertyProvenance.status,
            OntologyPropertyProvenance.confidence,
            OntologyPropertyProvenance.created_at,
            OntologyPropertyProvenance.updated_at,
            OntologyPropertyProvenance.projection_run_id,
            None,
            None,
        ),
        shape(
            "tabular",
            EntityTabularContribution,
            EntityTabularContribution.entity_id,
            None,
            None,
            None,
            EntityTabularContribution.mapping_id,
            None,
            None,
            EntityTabularContribution.created_at,
            EntityTabularContribution.updated_at,
            EntityTabularContribution.projection_run_id,
            None,
            EntityTabularContribution.row_key,
        ),
        shape(
            "document",
            EntityDocumentContribution,
            EntityDocumentContribution.entity_id,
            None,
            None,
            None,
            EntityDocumentContribution.document_id,
            None,
            None,
            EntityDocumentContribution.created_at,
            EntityDocumentContribution.updated_at,
            EntityDocumentContribution.projection_run_id,
            EntityDocumentContribution.mention_count,
            None,
        ),
        shape(
            "source",
            OntologyEntityContribution,
            OntologyEntityContribution.canonical_entity_id,
            None,
            None,
            OntologyEntityContribution.source_asset_kind,
            OntologyEntityContribution.source_asset_id,
            OntologyEntityContribution.status,
            None,
            OntologyEntityContribution.created_at,
            OntologyEntityContribution.updated_at,
            OntologyEntityContribution.projection_run_id,
            None,
            OntologyEntityContribution.contribution_key,
        ),
    ]
    statements = [
        scoped(statement, model, entity_column)
        .where(col(entity_column).in_(entity_ids))
        .where(*extra_filters)
        for statement, model, entity_column, extra_filters in (
            (statements[0], OntologyPropertyProvenance, OntologyPropertyProvenance.entity_id, ()),
            (statements[1], EntityTabularContribution, EntityTabularContribution.entity_id, ()),
            (statements[2], EntityDocumentContribution, EntityDocumentContribution.entity_id, ()),
            (
                statements[3],
                OntologyEntityContribution,
                OntologyEntityContribution.canonical_entity_id,
                # Ledgered edits are profile layers, not source evidence.
                (col(OntologyEntityContribution.source_asset_kind).not_in(LEDGER_KINDS),),
            ),
        )
    ]
    rows = session.execute(
        union_all(*statements).order_by(
            literal_column("3"),
            literal_column("1"),
            literal_column("15"),
            literal_column("16"),
            literal_column("17"),
            literal_column("2"),
        )
    ).all()
    result = {entity_id: empty_profile_sources() for entity_id in entity_ids}
    for row in rows:
        (
            kind,
            row_id,
            entity_id,
            name,
            value_fp,
            source_kind,
            source_id,
            status,
            confidence,
            created_at,
            updated_at,
            run_id,
            mention_count,
            contribution_key,
            _sort_name,
            _sort_created,
            _sort_updated,
        ) = row
        target = result.get(entity_id)
        if target is None:
            continue
        value = SimpleNamespace(
            id=row_id,
            entity_id=entity_id,
            property_name=name,
            value_fingerprint=value_fp,
            source_kind=source_kind,
            source_id=source_id,
            status=status,
            confidence=confidence,
            created_at=created_at,
            updated_at=updated_at,
            projection_run_id=run_id,
            mapping_id=source_id,
            row_key=contribution_key,
            document_id=source_id,
            mention_count=mention_count,
            source_asset_id=source_id,
            source_asset_kind=source_kind,
            contribution_key=contribution_key,
            canonical_entity_id=entity_id,
        )
        getattr(
            target,
            {
                "property": "property_rows",
                "tabular": "tabular_rows",
                "document": "document_rows",
                "source": "source_rows",
            }[kind],
        ).append(value)
    return result
