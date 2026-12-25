"""Writeback review responses obey saved read floors without requiring export grants."""

from datetime import datetime, timezone

import pytest
from sqlmodel import select

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.pipelines import ManagedPipelineWritebackEffect
from backend.modules.managed_pipelines.runtime import writeback
from backend.tests.integration.pipelines.test_pipeline_artifact_floors import _declassify, _prepared

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("action", ["list", "approve", "cancel", "retry"])
@pytest.mark.parametrize("restriction", ["read", "export"])
def test_reviewed_payload_keeps_old_floor(db_session, project, admin_client, action, restriction):
    admin_client.headers["X-Tenant-Id"] = str(project.tenant_id)
    actor = AccessPrincipal("user", str(project.owner_id))
    with tenant_scope(project.tenant_id), principal_scope(actor):
        source, current, node, nodes, keys, rule, grant = _prepared(
            db_session, project, restriction
        )
        writeback.dispatch_writeback_node(
            db_session,
            project=project,
            definition_node=node,
            run_node=current,
            run_nodes=nodes,
            actor_id=project.owner_id,
            now=datetime.now(timezone.utc),
        )
        effect = db_session.exec(select(ManagedPipelineWritebackEffect)).one()
        effect.status = "failed" if action == "retry" else "pending_review"
        db_session.add(effect)
        db_session.commit()
        before_status = effect.status
        effect_id, run_id = effect.id, effect.run_id
        _declassify(db_session, project, source, restriction, rule, grant)
    response = (
        admin_client.get(f"/api/admin/pipelines/runs/{run_id}/writebacks")
        if action == "list"
        else admin_client.post(f"/api/admin/pipelines/writebacks/{effect_id}/{action}")
    )
    if restriction == "read":
        assert response.status_code == 403
        assert "Private value" not in response.text
        db_session.refresh(effect)
        assert effect.status == before_status
    else:
        assert response.status_code == 200, response.text
        assert "Private value" in response.text


def test_writeback_review_uses_viewer_instead_of_saved_run_actor(db_session, project, admin_client):
    import uuid

    from backend.models.access.users import User
    from backend.modules.permissions.data_access.store import replace_principal_grants
    from backend.tests.support.guest_access import owner_role
    from backend.tests.support.http_fixtures import _token_for

    admin_client.headers["X-Tenant-Id"] = str(project.tenant_id)
    actor = AccessPrincipal("user", str(project.owner_id))
    with tenant_scope(project.tenant_id), principal_scope(actor):
        source, current, node, nodes, keys, rule, grant = _prepared(db_session, project, "read")
        writeback.dispatch_writeback_node(
            db_session,
            project=project,
            definition_node=node,
            run_node=current,
            run_nodes=nodes,
            actor_id=project.owner_id,
            now=datetime.now(timezone.utc),
        )
        db_session.commit()
        _declassify(db_session, project, source, "read", rule, grant)
        with owner_role(db_session):
            # The run person remains entitled; the distinct reviewing person
            # has administrative capability without this record clearance.
            replace_principal_grants(
                db_session,
                project.id,
                actor,
                source_kind="direct",
                source_id=grant,
                key_ids=[keys.keys["approved"]],
            )
            reviewer = User(
                email=f"reviewer-{uuid.uuid4()}@example.test",
                display_name="Reviewer",
                tenant_id=project.tenant_id,
                is_admin=True,
                is_active=True,
            )
            db_session.add(reviewer)
            db_session.flush()
        db_session.commit()
        admin_client.headers["Authorization"] = f"Bearer {_token_for(reviewer)}"
        run_id = current.run_id
    response = admin_client.get(f"/api/admin/pipelines/runs/{run_id}/writebacks")
    assert response.status_code == 403
    assert "Private value" not in response.text
