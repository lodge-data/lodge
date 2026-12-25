"""Shared helpers for tabular ontology materialization integration tests."""

# ruff: noqa: F401

from __future__ import annotations

import uuid
from datetime import date
from typing import Any

import pytest
from sqlmodel import Session, col, select

import backend.core.runtime.sessions as runtime_sessions
import backend.modules.ontology.source_writeback.cells as source_cells
import backend.modules.ontology.tabular_mapping as service
import backend.workers.runtime as worker_runtime
import backend.workers.tabular_property_index as property_index_worker
from backend.core.runtime import Claimed
from backend.core.tables.storage.tiered_read import TieredReadResult
from backend.models.access.users import User
from backend.models.assets.edges import AssetEdge
from backend.models.assets.materializations import AssetMaterialization
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.knowledge.ontology_property_provenance import OntologyPropertyProvenance
from backend.models.knowledge.ontology_relationship_contributions import (
    OntologyRelationshipContribution,
)
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    EntityTimeSeriesPropertyRef,
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
    TabularOntologyProfile,
    TabularOntologyProposal,
)
from backend.modules.asset_graph.assets.tabular_ontology import TABULAR_ONTOLOGY_PARTITION_SPEC
from backend.modules.asset_graph.core.dynamic_partitions import add_partition_key
from backend.modules.asset_graph.dispatch import dispatch_single_asset
from backend.modules.ontology.projection.async_runs import claim_materialization_run
from backend.modules.ontology.projection.runner import (
    CONTEXT_POLICY_ID,
    CONTEXT_POLICY_MODE,
    CONTEXT_TRIGGER_KIND,
    PROJECTION_TRIGGER_EVENT,
    PROJECTION_TRIGGER_MANUAL,
    PROJECTION_TRIGGER_PIPELINE,
    PROJECTION_TRIGGER_SCHEDULED,
    run_tabular_mapping_projection,
)
from backend.modules.ontology.projection_registry.deterministic_relationships import (
    TABULAR_RELATIONSHIP_JOIN_PROJECTOR_KEY,
    tabular_relationship_projector_id,
    tabular_relationship_write_scope,
)
from backend.modules.ontology.tabular_mapping import (
    MappingValidationError,
    approve_tabular_ontology_proposal,
    materialize_tabular_ontology_mapping,
    schema_fingerprint,
    validate_tabular_ontology_mapping,
)
from backend.modules.ontology.tabular_mapping.projectors.entity import (
    TABULAR_ENTITY_PROJECTOR_KEY,
    tabular_entity_projector_id,
)
from backend.tests.support.row_stream_helpers import fake_open_row_stream_by_table
from backend.workers.tabular_materialization import execute_materialization_run


def _columns(*names: str) -> list[dict[str, str]]:
    return [{"name": name, "type": "TEXT"} for name in names]


def _datatable(
    session: Session,
    project: Project,
    *,
    name: str,
    columns: list[dict[str, str]],
    pk_columns: list[str] | None = None,
    row_count: int = 0,
) -> DataTable:
    table = DataTable(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name=name,
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=columns,
        row_count=row_count,
        source_filename=f"{name}.csv",
        pk_columns=pk_columns,
    )
    session.add(table)
    session.commit()
    session.refresh(table)
    return table


def _seed_ontology(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_types: list[str],
    relationship_types: list[tuple[str, str, str]] | None = None,
    cardinalities: dict[str, str] | None = None,
) -> None:
    """Seed the registry. Relationship types are many_to_one unless overridden."""
    for entity_type in entity_types:
        session.add(
            EntityTypeDefinition(
                tenant_id=tenant_id,
                project_id=project_id,
                name=entity_type,
                display_name=entity_type.replace("_", " ").title(),
                properties=[],
            )
        )
    for name, from_type, to_type in relationship_types or []:
        session.add(
            RelationshipTypeDefinition(
                tenant_id=tenant_id,
                project_id=project_id,
                name=name,
                display_name=name.replace("_", " ").title(),
                from_entity_type=from_type,
                to_entity_type=to_type,
                cardinality=(cardinalities or {}).get(name, "many_to_one"),
                properties=[],
            )
        )
    session.commit()


def _mapping(
    session: Session,
    table: DataTable,
    *,
    entity_type: str,
    identity_columns: list[str],
    name_column: str | None,
    property_mappings: list[dict[str, str]] | None = None,
    relationship_mappings: list[dict[str, Any]] | None = None,
    version: int = 1,
) -> TabularOntologyMapping:
    config = {
        "entity_type": entity_type,
        "display_name": entity_type.replace("_", " ").title(),
        "identity_columns": identity_columns,
        "name_column": name_column,
        "property_mappings": property_mappings or [],
        "relationship_mappings": relationship_mappings or [],
        "schema_fingerprint": schema_fingerprint(table),
    }
    mapping = TabularOntologyMapping(
        tenant_id=table.tenant_id,
        project_id=table.project_id,
        datatable_id=table.id,
        version=version,
        status="active",
        name=f"{table.display_name} mapping",
        schema_fingerprint=schema_fingerprint(table),
        mapping_config=config,
    )
    session.add(mapping)
    session.commit()
    session.refresh(mapping)
    return mapping


def _proposal(
    session: Session,
    table: DataTable,
    mapping_config: dict[str, Any],
) -> TabularOntologyProposal:
    profile = TabularOntologyProfile(
        tenant_id=table.tenant_id,
        project_id=table.project_id,
        datatable_id=table.id,
        schema_fingerprint=schema_fingerprint(table),
        profile_fingerprint="test-profile",
        row_count=table.row_count or 0,
        column_profiles=[],
        candidate_keys=[],
        candidate_relationships=[],
        glossary_matches=[],
        warnings=[],
    )
    session.add(profile)
    session.flush()
    proposal = TabularOntologyProposal(
        tenant_id=table.tenant_id,
        project_id=table.project_id,
        datatable_id=table.id,
        profile_id=profile.id,
        status="draft",
        title=f"{table.display_name} proposal",
        proposal={},
        mapping_config=mapping_config,
        confidence=0.5,
    )
    session.add(proposal)
    session.commit()
    session.refresh(proposal)
    return proposal


def _patch_rows(
    monkeypatch: pytest.MonkeyPatch,
    rows_by_table: dict[uuid.UUID, list[dict[str, Any]]],
) -> None:

    monkeypatch.setattr(
        service,
        "open_row_stream",
        fake_open_row_stream_by_table(rows_by_table),
    )
    # A person's edit looks up the source rows an entity came from.
    monkeypatch.setattr(
        source_cells,
        "open_row_stream",
        fake_open_row_stream_by_table(rows_by_table),
        raising=False,
    )


def _entities(session: Session, project: Project) -> list[Entity]:
    return list(
        session.scalars(
            select(Entity)
            .where(col(Entity.project_id) == project.id)
            .order_by(col(Entity.canonical_name).asc())
        ).all()
    )


def _graph_state(session: Session, project: Project) -> dict[str, Any]:
    entities = _entities(session, project)
    contributions = list(
        session.scalars(
            select(EntityTabularContribution)
            .where(col(EntityTabularContribution.project_id) == project.id)
            .order_by(col(EntityTabularContribution.row_key).asc())
        ).all()
    )
    return {
        "entities": [
            (
                entity.entity_type,
                entity.canonical_name,
                dict(entity.properties or {}),
                entity.archived_at is not None,
            )
            for entity in entities
        ],
        "contributions": [
            (
                contribution.row_key,
                contribution.identity_values,
                contribution.source_columns,
                contribution.review_status,
            )
            for contribution in contributions
        ],
    }


def _profile_for(table: DataTable, columns: list[str]) -> TabularOntologyProfile:
    return TabularOntologyProfile(
        tenant_id=table.tenant_id,
        project_id=table.project_id,
        datatable_id=table.id,
        schema_fingerprint=schema_fingerprint(table),
        profile_fingerprint="test-profile",
        row_count=table.row_count or 0,
        column_profiles=[
            {"name": name, "property_type": "string", "distinct_rate": 1.0} for name in columns
        ],
        candidate_keys=[],
        candidate_relationships=[],
        glossary_matches=[],
        warnings=[],
    )


def _crypto_observations_table(session: Session, project: Project) -> DataTable:
    return _datatable(
        session,
        project,
        name="Crypto Observations",
        columns=[
            {"name": "coin_id", "type": "TEXT"},
            {"name": "timestamp", "type": "TEXT"},
            {"name": "price", "type": "NUMERIC"},
        ],
        pk_columns=["coin_id", "timestamp"],
        row_count=4,
    )


def _crypto_observations_mapping(
    session: Session,
    table: DataTable,
    *,
    aggregation: str = "latest_per_identity",
    latest_recency_column: str | None = "timestamp",
) -> TabularOntologyMapping:
    config: dict[str, Any] = {
        "entity_type": "cryptocurrency",
        "display_name": "Cryptocurrency",
        "identity_columns": ["coin_id"],
        "name_column": None,
        "property_mappings": [
            {"property": "price", "column": "price", "type": "number"},
        ],
        "relationship_mappings": [],
        "schema_fingerprint": schema_fingerprint(table),
        "aggregation": aggregation,
    }
    if latest_recency_column is not None:
        config["latest_recency_column"] = latest_recency_column
    mapping = TabularOntologyMapping(
        tenant_id=table.tenant_id,
        project_id=table.project_id,
        datatable_id=table.id,
        version=1,
        status="active",
        name=f"{table.display_name} mapping",
        schema_fingerprint=schema_fingerprint(table),
        mapping_config=config,
    )
    session.add(mapping)
    session.commit()
    session.refresh(mapping)
    return mapping


def _crypto_observations_time_series_mapping(
    session: Session,
    table: DataTable,
    *,
    time_series_properties: list[dict[str, str]] | None = None,
) -> TabularOntologyMapping:
    if time_series_properties is None:
        time_series_properties = [
            {
                "property": "price",
                "timestamp_column": "timestamp",
                "value_column": "price",
                "value_type": "number",
            }
        ]
    config: dict[str, Any] = {
        "entity_type": "cryptocurrency",
        "display_name": "Cryptocurrency",
        "identity_columns": ["coin_id"],
        "name_column": None,
        "property_mappings": [],
        "relationship_mappings": [],
        "schema_fingerprint": schema_fingerprint(table),
        "aggregation": "time_series",
        "time_series_properties": time_series_properties,
    }
    mapping = TabularOntologyMapping(
        tenant_id=table.tenant_id,
        project_id=table.project_id,
        datatable_id=table.id,
        version=1,
        status="active",
        name=f"{table.display_name} mapping",
        schema_fingerprint=schema_fingerprint(table),
        mapping_config=config,
    )
    session.add(mapping)
    session.commit()
    session.refresh(mapping)
    return mapping


def _complete_queued_materialization(
    session: Session,
    run_id: uuid.UUID,
    session_factory,
    monkeypatch: pytest.MonkeyPatch,
    *,
    expected_status: str = "completed",
    lease: Any = None,
) -> TabularOntologyMaterializationRun:
    """Drive an asset-graph enqueue through its real claimed worker path.

    ``lease`` substitutes the in-process lease handle, so a test can lose the
    database lease at an exact checkpoint.
    """

    class _Lease:
        def check(self) -> None:
            return None

        def prepare_terminalization(self) -> None:
            return None

    claim = claim_materialization_run(session, run_id=run_id)
    assert isinstance(claim, Claimed)
    session.commit()
    monkeypatch.setattr(worker_runtime, "get_session", session_factory)
    monkeypatch.setattr(runtime_sessions, "progress_session", session_factory)
    monkeypatch.setattr(property_index_worker, "progress_session", session_factory)
    monkeypatch.setattr(
        property_index_worker.run_tabular_property_index_actor,
        "send",
        lambda *_args, **_kwargs: None,
    )
    execute_materialization_run(
        run_id=run_id,
        lease=lease if lease is not None else _Lease(),  # type: ignore[arg-type]
        lease_token=claim.lease_token,
        include_inferred_relationships=False,
    )
    session.expire_all()
    completed = session.get(TabularOntologyMaterializationRun, run_id)
    assert completed is not None and completed.status == expected_status
    return completed


__all__ = [name for name in globals() if not name.startswith("__")]
