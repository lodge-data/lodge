"""Shared helpers for network graph projection tests."""

# ruff: noqa: F401

from __future__ import annotations

import math
import uuid
from datetime import datetime, timezone
from types import MappingProxyType

import networkx as nx
import pytest
from sqlmodel import Session, col, select

import backend.core.network.graph.analysis as network_analysis
import backend.core.network.projections as projection_cache
from backend.core.network.projections import (
    NETWORK_GRAPH_LAYOUT_ALGORITHM,
    NETWORK_GRAPH_PROJECTION_ASSET_KEY,
    load_projected_graph_window,
    materialize_network_graph_projection,
)
from backend.models.assets.materializations import AssetMaterialization
from backend.models.events.domain_events import DomainEvent
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.identity_resolution import (
    GRAPH_REVISION_ACTIVE,
    GRAPH_REVISION_INACTIVE,
    EntityGraphRevision,
    EntityGraphRevisionMembership,
)
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.projects.projects import Project
from backend.models.workspaces.network_graph_projections import (
    NetworkGraphProjection,
    NetworkGraphProjectionEdge,
    NetworkGraphProjectionNode,
)
from backend.modules.asset_graph import RunContext, get_asset
from backend.modules.asset_graph.assets import ensure_asset_registrations
from backend.modules.asset_graph.assets.network_graph_projection import (
    NETWORK_GRAPH_PROJECTION_PARTITION_SPEC,
    materialize_network_graph_projection_asset,
    register_network_graph_projection_asset,
)
from backend.modules.asset_graph.core.dynamic_partitions import has_partition_key
from backend.modules.asset_graph.core.registry import _clear_registry
from backend.modules.assets.types import AssetKind

pytestmark = pytest.mark.unit


def _ensure_registered():
    _clear_registry()
    register_network_graph_projection_asset()
    yield
    _clear_registry()
    ensure_asset_registrations()


def _seed_graph(db_session: Session, project: Project) -> tuple[Entity, Entity, EntityRelationship]:
    ada = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Ada",
        mention_count=3,
    )
    lab = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name="Lovelace Lab",
        mention_count=2,
    )
    rel = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=ada.id,
        to_entity_id=lab.id,
        relationship_type="works_at",
        properties={"role": "researcher"},
        confidence=0.9,
    )
    db_session.add(ada)
    db_session.add(lab)
    db_session.add(rel)
    db_session.commit()
    return ada, lab, rel


def _context(
    db_session: Session,
    *,
    project: Project,
    metadata: dict[str, str] | None = None,
) -> RunContext:
    return RunContext(
        session=db_session,
        upstream=MappingProxyType({}),
        now=datetime.now(timezone.utc),
        partition_key=str(project.id),
        metadata=MappingProxyType(metadata or {}),
    )


__all__ = [name for name in globals() if not name.startswith("__")]
