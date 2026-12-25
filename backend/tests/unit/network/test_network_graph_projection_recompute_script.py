"""Tests for the network graph projection recompute operator script."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session, col, select

import backend.core.network.projections.materialization as projection_materialization
from backend.core.network.projections.materialization import materialize_network_graph_projection
from backend.models.assets.materializations import AssetMaterialization
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.projects.projects import Project
from backend.modules.assets.types import AssetKind
from backend.scripts.repairs.network_graph_projection_recompute import (
    recompute_project_network_projection,
)


def test_recompute_project_network_projection_refreshes_stale_rows(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Ada",
    )
    target = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name="Lovelace Lab",
    )
    db_session.add(source)
    db_session.add(target)
    db_session.add(
        EntityRelationship(
            tenant_id=project.tenant_id,
            project_id=project.id,
            from_entity_id=source.id,
            to_entity_id=target.id,
            relationship_type="works_at",
        )
    )
    db_session.commit()

    original = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    db_session.commit()

    new_target = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name="Analytical Engine Institute",
    )
    db_session.add(new_target)
    db_session.add(
        EntityRelationship(
            tenant_id=project.tenant_id,
            project_id=project.id,
            from_entity_id=source.id,
            to_entity_id=new_target.id,
            relationship_type="works_at",
        )
    )
    db_session.commit()

    monkeypatch.setattr(
        projection_materialization,
        "maintain_committed_network_graph_projection_tables",
        lambda _session, **_kwargs: None,
    )
    payload = recompute_project_network_projection(db_session, project_id=project.id)

    assert payload["status"] == "fresh"
    assert payload["previous_projection"]["status"] == "stale"
    assert payload["previous_projection"]["edge_count"] == 1
    assert payload["previous_projection"]["signature"] != payload["projection"]["signature"]
    assert payload["projection"]["id"] == str(original.id)
    assert payload["projection"]["node_count"] == 3
    assert payload["projection"]["edge_count"] == 2
    assert payload["projection"]["signature"] == payload["projection"]["current_signature"]
    assert (
        payload["projection"]["metadata_json"]["post_commit_projection_table_maintenance_sec"]
        >= 0
    )
    materialization_count = db_session.exec(
        select(col(AssetMaterialization.id)).where(
            col(AssetMaterialization.asset_kind) == AssetKind.NETWORK_GRAPH_PROJECTION.value,
            col(AssetMaterialization.asset_id) == uuid.UUID(payload["projection"]["id"]),
        )
    ).all()
    assert len(materialization_count) == 2
