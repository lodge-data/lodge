"""One-time helpers for machine telemetry connectors made before their live pipeline.

``adopt_connectors`` gives a connector that is in no pipeline its live pipeline.

No connection creates a pipeline on its own: a person creates one from the
connection page ("Create a pipeline for this connection"), which also says how
many messages are waiting while nothing reads them. This helper exists for
connectors from before that, such as sources converted by migration 0664; it is
safe to run again. A connector that already appears in any pipeline, running,
paused or with its step switched off, is left alone, so an operator's choice is
never undone. One connector failing does not stop the others.

``adopt_identity_claims`` declares each stream mapping's ``entity_key`` as an
entity-unique identifier (what new stream mappings are seeded with) and writes
the claims for the entities the mapping already made, so a table derived from a
stream can join its rows onto those entities.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from typing import Callable

from sqlmodel import Session, col, select

from backend.core.middleware.tenant_context import tenant_scope
from backend.models.connectors.configs import ConnectorConfig
from backend.models.pipelines import ManagedPipelineNodeType
from backend.models.pipelines.definitions import ManagedPipelineDefinition, ManagedPipelineNode
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.machine_intake.feeds import SOURCE_PREFIX, identity_namespace
from backend.modules.machine_intake.sources import CONNECTOR_TYPE
from backend.modules.ontology.observations.identity_claims import (
    ensure_claim_namespaces,
    entity_unique_claims,
)

logger = logging.getLogger(__name__)
_CONNECTOR_SYNC = ManagedPipelineNodeType.CONNECTOR_SYNC.value


@dataclass
class AdoptionResult:
    created: list[tuple[uuid.UUID, uuid.UUID]] = field(default_factory=list)
    already_piped: list[uuid.UUID] = field(default_factory=list)
    failed: list[tuple[uuid.UUID, str]] = field(default_factory=list)


def adopt_connectors(session_factory: Callable[[], Session]) -> AdoptionResult:
    result = AdoptionResult()
    with session_factory() as session:
        connectors = [
            (row.id, row.tenant_id)
            for row in session.exec(
                select(ConnectorConfig).where(col(ConnectorConfig.connector_type) == CONNECTOR_TYPE)
            ).all()
        ]
    for connector_id, tenant_id in connectors:
        try:
            _adopt_one(session_factory, connector_id, tenant_id, result)
        except Exception as exc:  # noqa: BLE001 - reported per connector, others continue.
            logger.exception("could not adopt machine telemetry connector %s", connector_id)
            result.failed.append((connector_id, str(exc)))
    return result


def _adopt_one(
    session_factory: Callable[[], Session],
    connector_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    result: AdoptionResult,
) -> None:
    from backend.modules.managed_pipelines.connector_pipelines import (
        ensure_declared_live_pipeline,
    )

    with tenant_scope(tenant_id), session_factory() as session:
        connector = session.get(ConnectorConfig, connector_id)
        if connector is None:
            return
        if _in_any_pipeline(session, connector):
            result.already_piped.append(connector_id)
            return
        project = session.get(Project, connector.project_id)
        if project is None:
            return
        definition = ensure_declared_live_pipeline(
            session, project=project, connector=connector, actor_id=project.owner_id
        )
        session.commit()
        if definition is not None:
            result.created.append((connector_id, definition.id))
            logger.info(
                "created live pipeline %s for machine telemetry connector %s",
                definition.id,
                connector_id,
            )


def adopt_identity_claims(session_factory: Callable[[], Session]) -> list[uuid.UUID]:
    """Declare the entity-unique key on stream mappings that lack one; the mappings
    changed. A mapping that already declares ``identity_resolution`` is the
    operator's and is left alone."""

    from backend.modules.ontology.tabular_mapping.identifiers.claims import (
        backfill_source_defined_identifier_claims_for_project,
    )

    with session_factory() as session:
        connectors = [
            (row.id, row.tenant_id, row.project_id)
            for row in session.exec(
                select(ConnectorConfig).where(col(ConnectorConfig.connector_type) == CONNECTOR_TYPE)
            ).all()
        ]
    changed: list[uuid.UUID] = []
    for connector_id, tenant_id, project_id in connectors:
        with tenant_scope(tenant_id), session_factory() as session:
            entity_types: set[str] = set()
            for mapping in _stream_mappings(session, project_id, connector_id):
                config = dict(mapping.mapping_config or {})
                entity_type = str(config.get("entity_type") or "")
                if "identity_resolution" in config or not entity_type:
                    continue
                config["identity_resolution"] = entity_unique_claims(
                    identity_namespace(entity_type), "entity_key"
                )
                ensure_claim_namespaces(
                    session,
                    tenant_id=tenant_id,
                    identity_resolution=config["identity_resolution"],
                    description=f"{entity_type} key from machine telemetry.",
                )
                mapping.mapping_config = config
                session.add(mapping)
                changed.append(mapping.id)
                entity_types.add(entity_type)
            session.flush()
            for entity_type in sorted(entity_types):
                written = backfill_source_defined_identifier_claims_for_project(
                    session,
                    tenant_id=tenant_id,
                    project_id=project_id,
                    entity_type_name=entity_type,
                )
                logger.info(
                    "machine telemetry connector %s: %s %s identifier claims written",
                    connector_id,
                    written,
                    entity_type,
                )
            session.commit()
    return changed


def _stream_mappings(
    session: Session, project_id: uuid.UUID, connector_id: uuid.UUID
) -> list[TabularOntologyMapping]:
    return list(
        session.exec(
            select(TabularOntologyMapping)
            .join(DataTable, col(DataTable.id) == col(TabularOntologyMapping.datatable_id))
            .where(col(DataTable.project_id) == project_id)
            .where(col(DataTable.source_path).startswith(f"{SOURCE_PREFIX}:{connector_id}:"))
            .where(col(TabularOntologyMapping.status) == "active")
        ).all()
    )


def _in_any_pipeline(session: Session, connector: ConnectorConfig) -> bool:
    return (
        session.exec(
            select(ManagedPipelineNode.id)
            .join(
                ManagedPipelineDefinition,
                col(ManagedPipelineNode.definition_id) == col(ManagedPipelineDefinition.id),
            )
            .where(col(ManagedPipelineDefinition.project_id) == connector.project_id)
            .where(col(ManagedPipelineDefinition.archived_at).is_(None))
            .where(col(ManagedPipelineNode.node_type) == _CONNECTOR_SYNC)
            .where(ManagedPipelineNode.config["connector_id"].as_string() == str(connector.id))
        ).first()
        is not None
    )


__all__ = ["AdoptionResult", "adopt_connectors", "adopt_identity_claims"]
