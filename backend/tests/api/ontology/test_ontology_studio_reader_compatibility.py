"""Project Studio evidence stays governed across lineage and legacy readers."""

import json
import uuid

from backend.tests.api.apps.asset_lineage_helpers import seed_historical_edge
from backend.tests.api.apps.lineage_bundle_export_helpers import open_bundle


def test_project_tool_neighbor_is_preserved_in_graph_trace_and_export(
    admin_client, db_session, project, admin_user, async_redis
):
    created = admin_client.post("/api/research/conversations", json={"project_id": str(project.id)})
    assert created.status_code == 200, created.text
    conversation = created.json()["id"]
    # Retained rows model an overlapping newer writer. The authoring tool's
    # provenance tests exercise the normal emitter separately.
    edge = seed_historical_edge(
        db_session,
        tenant_id=project.tenant_id,
        upstream_kind="conversation",
        upstream_id=uuid.UUID(conversation),
        downstream_kind="ontology_studio",
        downstream_id=project.id,
        edge_type="agent_action",
        emitter_kind="agent",
        conversation_id=uuid.UUID(conversation),
        created_by=admin_user.id,
        edge_metadata={"action": "update_settings", "origin_class": "action_only"},
    )
    db_session.commit()
    graph = admin_client.get(f"/api/assets/conversation/{conversation}/lineage")
    assert graph.status_code == 200, graph.text
    assert any(item["id"] == str(edge.id) for item in graph.json()["edges"])
    assert any(
        item["kind"] == "ontology_studio" and item["id"] == str(project.id) and item["accessible"]
        for item in graph.json()["nodes"]
    )
    trace = admin_client.get(f"/api/assets/conversation/{conversation}/trace")
    assert trace.status_code == 200, trace.text
    assert any(item["kind"] == "ontology_studio" for item in trace.json()["nodes"])
    exported = admin_client.get(f"/api/assets/conversation/{conversation}/lineage-bundle.zip")
    assert exported.status_code == 200, exported.text
    manifest, files = open_bundle(exported.content)
    assert any(item["id"] == str(edge.id) for item in manifest["edges"])
    tool = next(item for item in manifest["assets"] if item["kind"] == "ontology_studio")
    assert json.loads(files[tool["content_path"]]) == {
        "id": str(project.id),
        "project_id": str(project.id),
        "name": "Ontology Studio",
    }
    assert (
        admin_client.get(f"/api/research/conversations/{conversation}/metadata").status_code == 200
    )
    assert admin_client.get(f"/api/research/conversations/{conversation}/tabs").status_code == 200


def test_project_tool_has_no_file_operations_or_nonmember_access(
    admin_client, user_client, project
):
    from backend.modules.assets import AssetKind, get_kind
    from backend.modules.library.transfers.capabilities import refusal

    module = get_kind(AssetKind.ONTOLOGY_STUDIO)
    assert not module.creatable and not module.gallery_visible
    assert refusal(AssetKind.ONTOLOGY_STUDIO, "copy")
    assert refusal(AssetKind.ONTOLOGY_STUDIO, "download")
    assert admin_client.post(f"/api/assets/ontology_studio/{project.id}/archive").status_code == 405
    response = admin_client.put(
        f"/api/projects/{project.id}/assets/ontology_studio/{project.id}/sharing",
        json={"expected_revision": "0" * 64, "general_access": "restricted", "recipients": []},
    )
    assert response.status_code == 422, response.text
    response = user_client.get(f"/api/assets/ontology_studio/{project.id}/lineage")
    assert response.status_code == 404, response.text


def test_narrow_nonowner_member_keeps_tool_neighbor_until_capability_revocation(
    admin_client, db_session, project, admin_user, async_redis
):
    from backend.core.authz.capabilities import KNOWN_CAPABILITIES
    from backend.models.access.users import User
    from backend.models.communications.conversations import Conversation
    from backend.models.projects.members import ProjectMember
    from backend.models.projects.projects import Project
    from backend.modules.permissions.role_definitions import create_role, update_role
    from backend.tests.support.http_fixtures import _token_for

    capabilities = ["project.read", "asset.read.metadata", "ontology.workspace.read"]
    other = Project(
        name="Member's linked project", tenant_id=project.tenant_id, owner_id=admin_user.id
    )
    member = User(
        email=f"narrow-studio-{uuid.uuid4().hex}@test.local",
        display_name="Studio reader",
        tenant_id=project.tenant_id,
        is_active=True,
    )
    db_session.add_all([other, member])
    db_session.flush()
    roles = []
    for current in (project, other):
        role = create_role(
            db_session,
            tenant_id=current.tenant_id,
            project_id=current.id,
            key="studio_reader",
            name="Studio reader",
            capabilities=capabilities,
            actor_capabilities=frozenset(KNOWN_CAPABILITIES),
        )
        roles.append(role)
        db_session.add(
            ProjectMember(
                project_id=current.id,
                tenant_id=current.tenant_id,
                user_id=member.id,
                role_id=role.id,
            )
        )
    conversation = Conversation(
        project_id=project.id,
        tenant_id=project.tenant_id,
        user_id=member.id,
        title="Member evidence",
    )
    db_session.add(conversation)
    db_session.flush()
    seed_historical_edge(
        db_session,
        tenant_id=project.tenant_id,
        upstream_kind="conversation",
        upstream_id=conversation.id,
        downstream_kind="ontology_studio",
        downstream_id=other.id,
        edge_type="agent_action",
        emitter_kind="agent",
        created_by=member.id,
        conversation_id=conversation.id,
    )
    db_session.commit()
    admin_client.headers["Authorization"] = f"Bearer {_token_for(member)}"
    assert not member.is_admin and other.owner_id != member.id
    for suffix in ("lineage", "trace"):
        direct = admin_client.get(f"/api/assets/ontology_studio/{other.id}/{suffix}")
        assert direct.status_code == 200, direct.text
        linked = admin_client.get(f"/api/assets/conversation/{conversation.id}/{suffix}")
        assert linked.status_code == 200, linked.text
        assert any(
            row["kind"] == "ontology_studio" and row["id"] == str(other.id) and row["accessible"]
            for row in linked.json()["nodes"]
        ), linked.json()
    from backend.core.auth.base import AuthUser
    from backend.modules.lineage.access import accessible_project_ids, visible_asset_refs

    scoped = AuthUser(
        user_id=str(member.id),
        email=member.email,
        display_name=member.display_name,
        tenant_id=member.tenant_id,
        granted_project_ids=[project.id],
        granted_scopes=["read:projects"],
        api_key_id=uuid.uuid4(),
    )
    assert accessible_project_ids(db_session, [project.id, other.id], scoped) == {project.id}
    from backend.modules.assets import AssetKind

    ref = (AssetKind.ONTOLOGY_STUDIO, other.id)
    assert (
        visible_asset_refs(
            db_session,
            refs=[ref],
            project_map={ref: other.id},
            visible_project_ids={project.id, other.id},
            user=scoped,
        )
        == set()
    )
    update_role(
        db_session,
        roles[1].id,
        tenant_id=project.tenant_id,
        capabilities=["project.read", "asset.read.metadata"],
        actor_capabilities=frozenset(KNOWN_CAPABILITIES),
    )
    db_session.commit()
    for suffix in ("lineage", "trace"):
        assert (
            admin_client.get(f"/api/assets/ontology_studio/{other.id}/{suffix}").status_code == 404
        )
        linked = admin_client.get(f"/api/assets/conversation/{conversation.id}/{suffix}")
        assert linked.status_code == 200, linked.text
        assert not any(
            row["kind"] == "ontology_studio" and row["accessible"] for row in linked.json()["nodes"]
        )
