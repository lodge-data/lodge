"""Network projection state metadata must use validated active revisions."""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlmodel import Session

import backend.api.network.projection_state as projection_state
import backend.modules.asset_graph.assets.network_graph_projection as graph_projection_asset
from backend.api.network.projection_state import (
    _enqueue_projection_recompute,
    _network_projection_meta,
    _projection_status,
)
from backend.core.network.projections.inputs_watermark import (
    INPUTS_AS_OF_KEY,
    read_inputs_watermark,
)
from backend.models.assets.graph_executions import (
    AssetGraphExecution,
    AssetGraphExecutionStatus,
)
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import (
    GRAPH_REVISION_ACTIVE,
    GRAPH_REVISION_INACTIVE,
    EntityGraphRevision,
)
from backend.models.projects.projects import Project
from backend.models.workspaces.network_graph_projections import NetworkGraphProjection

pytestmark = pytest.mark.unit


def test_network_projection_meta_ignores_inactive_project_revision_pointer(
    db_session: Session,
    project: Project,
) -> None:
    revision = EntityGraphRevision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=1,
        status=GRAPH_REVISION_INACTIVE,
        source_kind="test",
    )
    db_session.add(revision)
    db_session.flush()
    project.active_entity_graph_revision_id = revision.id
    db_session.add(project)
    db_session.commit()

    payload = _network_projection_meta(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        projection=None,
        status="missing",
        current_signature="signature",
        can_recompute=False,
    )

    assert "active_entity_graph_revision_id" not in payload
    assert payload["status"] == "missing"
    assert payload["stale_blocked_reason"] == (
        "network graph projection is missing; recompute is required before rendering"
    )


def test_network_projection_meta_reports_valid_active_revision_pointer(
    db_session: Session,
    project: Project,
) -> None:
    revision = EntityGraphRevision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=1,
        status=GRAPH_REVISION_ACTIVE,
        source_kind="test",
    )
    db_session.add(revision)
    db_session.flush()
    project.active_entity_graph_revision_id = revision.id
    db_session.add(project)
    db_session.commit()

    payload = _network_projection_meta(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        projection=None,
        status="missing",
        current_signature="signature",
        can_recompute=False,
    )

    assert payload["active_entity_graph_revision_id"] == str(revision.id)


def test_projection_status_skips_signature_when_projection_inputs_are_unchanged(
    db_session: Session,
    project: Project,
) -> None:
    projection = NetworkGraphProjection(
        tenant_id=project.tenant_id,
        project_id=project.id,
        graph_signature="stored-signature",
        layout_algorithm=projection_state.NETWORK_GRAPH_LAYOUT_ALGORITHM,
        metadata_json={
            "active_entity_graph_revision_id": None,
            INPUTS_AS_OF_KEY: read_inputs_watermark().isoformat(),
        },
    )
    db_session.add(projection)
    db_session.commit()

    loaded_projection, status, current_signature = _projection_status(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )

    assert loaded_projection is not None
    assert loaded_projection.id == projection.id
    assert status == "fresh"
    assert current_signature == "stored-signature"


def test_projection_status_reports_stale_without_recomputing_signature(
    db_session: Session,
    project: Project,
) -> None:
    projection = NetworkGraphProjection(
        tenant_id=project.tenant_id,
        project_id=project.id,
        graph_signature="old-signature",
        layout_algorithm=projection_state.NETWORK_GRAPH_LAYOUT_ALGORITHM,
        updated_at=utcnow() - timedelta(days=1),
        metadata_json={"active_entity_graph_revision_id": None},
    )
    db_session.add(projection)
    db_session.flush()
    db_session.add(
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="company",
            canonical_name="Changed Input",
        )
    )
    db_session.commit()

    loaded_projection, status, current_signature = _projection_status(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )

    assert loaded_projection is not None
    assert loaded_projection.id == projection.id
    assert status == "stale"
    assert current_signature == "old-signature"


def test_projection_recompute_enqueue_reuses_running_execution(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    execution = AssetGraphExecution(
        tenant_id=project.tenant_id,
        asset_key=graph_projection_asset.NETWORK_GRAPH_PROJECTION_ASSET_KEY,
        partition_key=str(project.id),
        dedupe_key=f"{project.tenant_id}:network_graph_projection:{project.id}",
        status=AssetGraphExecutionStatus.RUNNING,
        attempts=1,
        max_attempts=4,
        source="existing",
    )
    db_session.add(execution)
    db_session.commit()

    def fail_enqueue(*_args, **_kwargs):
        raise AssertionError("running projection execution should be reused")

    monkeypatch.setattr(graph_projection_asset, "enqueue_asset_execution", fail_enqueue)

    reused = _enqueue_projection_recompute(
        db_session,
        project=project,
        source="polling_request",
    )

    assert reused.id == execution.id
