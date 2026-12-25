"""Rebuild the typed property-value index from the JSONB display model.

The typed table is a DERIVED index: this script re-syncs it for every active
entity and relationship in a project (repair / rebuild after definition
changes; normal writes keep it in sync inline).

Usage:
    uv run python -m backend.scripts.ontology.ontology_property_values_backfill --project-id <uuid>
"""

from __future__ import annotations

import argparse
import uuid

from sqlmodel import Session, col, create_engine, select

from backend.config import settings
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.registry import register_models
from backend.modules.ontology.property_values.service import (
    property_definitions_for_project,
    sync_entity_property_values,
    sync_relationship_property_values,
)

_BATCH = 500


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-id", required=True, type=uuid.UUID)
    args = parser.parse_args()

    register_models()
    engine = create_engine(settings.database_url.replace("+asyncpg", ""))
    with Session(engine) as session:
        project_id = args.project_id
        # Definitions per tenant scope, loaded lazily: legacy projects can mix
        # NULL-tenant and tenanted rows, and syncing with the wrong scope's
        # definitions would delete the other scope's typed rows.
        definitions_by_tenant: dict = {}

        def _definitions_for(tenant_id):
            if tenant_id not in definitions_by_tenant:
                definitions_by_tenant[tenant_id] = property_definitions_for_project(
                    session, tenant_id=tenant_id, project_id=project_id
                )
            return definitions_by_tenant[tenant_id]

        synced_entities = 0
        changed = 0
        stmt = (
            select(Entity)
            .where(
                col(Entity.project_id) == project_id,
                col(Entity.archived_at).is_(None),
            )
            .execution_options(yield_per=_BATCH)
        )
        for entity in session.scalars(stmt):
            changed += sync_entity_property_values(
                session, entity, definitions_by_name=_definitions_for(entity.tenant_id)
            )
            synced_entities += 1
            if synced_entities % _BATCH == 0:
                session.commit()
        session.commit()
        print(f"entities synced: {synced_entities} (rows changed: {changed})")

        synced_edges = 0
        edge_changed = 0
        edge_stmt = (
            select(EntityRelationship)
            .where(col(EntityRelationship.project_id) == project_id)
            .execution_options(yield_per=_BATCH)
        )
        for relationship in session.scalars(edge_stmt):
            edge_changed += sync_relationship_property_values(
                session,
                relationship,
                definitions_by_name=_definitions_for(relationship.tenant_id),
            )
            synced_edges += 1
            if synced_edges % _BATCH == 0:
                session.commit()
        session.commit()
        print(f"relationships synced: {synced_edges} (rows changed: {edge_changed})")


if __name__ == "__main__":
    main()
