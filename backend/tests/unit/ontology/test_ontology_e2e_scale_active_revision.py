"""Scale harness active revision validation."""

from __future__ import annotations

from sqlmodel import Session

from backend.core.network.projections import materialize_network_graph_projection
from backend.models.knowledge.identity_resolution import (
    GRAPH_REVISION_INACTIVE,
    EntityGraphRevision,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.e2e_scale.harness import _projection_validation
from backend.modules.ontology.identity_resolution.revisions.revisions import (
    active_entity_graph_revision_id,
)


def test_active_revision_id_ignores_inactive_project_pointer(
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

    assert active_entity_graph_revision_id(db_session, project_id=project.id) is None


def test_scale_projection_validation_uses_validated_active_revision(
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

    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    payload = _projection_validation(db_session, project=project, projection=projection)

    assert payload["active_entity_graph_revision_id"] is None
    assert payload["expected_active_entity_graph_revision_id"] is None
    assert payload["fresh"] is True
