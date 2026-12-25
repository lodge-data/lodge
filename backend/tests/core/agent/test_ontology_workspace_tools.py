from __future__ import annotations

import asyncio

import pytest
from sqlmodel import Session, col, select

from backend.core.agent.contracts import AgentInvocationContext
from backend.core.agent.loop.model_payload import PageSpec
from backend.core.agent.ontology_workspace import (
    OntologyWorkspaceControlTool,
    QueryOntologyWorkspaceTool,
)
from backend.models.access.users import User
from backend.models.communications.conversations import Conversation
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_geo_positions import (
    PLACEMENT_STATUS_PLACED,
    EntityGeoPosition,
)
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    STRATUM_WORLD,
    EntityTypeDefinition,
)
from backend.models.knowledge.relationship_type_definitions import (
    RelationshipTypeDefinition,
)
from backend.models.projects.projects import Project
from backend.models.workspaces.ontology import OntologyWorkspace
from backend.modules.ontology.validation_report import build_ontology_validation_report
from backend.modules.permissions import add_member
from backend.tests.core.agent.workspace_build_tool_test_helpers import auth_user
from backend.tests.support.geo_seed_helpers import LAT_LON_BINDING, LAT_LON_PROPERTIES

pytestmark = [pytest.mark.unit, pytest.mark.usefixtures("acting_admin")]


def _run(coro):
    return asyncio.run(coro)


def _geo_position(db_session: Session, entity_id) -> EntityGeoPosition | None:
    return db_session.scalars(
        select(EntityGeoPosition).where(col(EntityGeoPosition.entity_id) == entity_id)
    ).one_or_none()


def _entity_type_row(
    db_session: Session,
    project: Project,
    name: str,
) -> EntityTypeDefinition:
    return db_session.scalars(
        select(EntityTypeDefinition).where(
            col(EntityTypeDefinition.project_id) == project.id,
            col(EntityTypeDefinition.name) == name,
        )
    ).one()


def _ontology_workspace(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> OntologyWorkspace:
    workspace = OntologyWorkspace(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Ontology Studio",
        created_by=admin_user.id,
    )
    db_session.add(workspace)
    db_session.commit()
    db_session.refresh(workspace)
    return workspace


def _control_tool(
    session_factory,
    project: Project,
    user: User,
    workspace: OntologyWorkspace | None = None,
    conversation: Conversation | None = None,
) -> OntologyWorkspaceControlTool:
    tool = OntologyWorkspaceControlTool(
        session_factory,
        project.id,
        user_id=user.id,
        auth_user=auth_user(user),
        fallback_workspace_id=str(workspace.id) if workspace else None,
    )
    tool.set_invocation_context(
        AgentInvocationContext(
            conversation_id=conversation.id if conversation else None,
            model_id="codex-test",
            tool_name=tool.name(),
            tool_call_id="call-test",
            turn_index=0,
            user_id=user.id,
        )
    )
    return tool


def _conversation(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> Conversation:
    conversation = Conversation(
        tenant_id=project.tenant_id,
        project_id=project.id,
        user_id=admin_user.id,
        title="Ontology test",
    )
    db_session.add(conversation)
    db_session.commit()
    db_session.refresh(conversation)
    return conversation


def test_control_create_entity_type_uses_existing_validator(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    workspace = _ontology_workspace(db_session, project, admin_user)
    conversation = _conversation(db_session, project, admin_user)
    tool = _control_tool(session_factory, project, admin_user, workspace, conversation)

    created = _run(
        tool.execute(
            {
                "action": "create_entity_type",
                "name": "person",
                "display_name": "Person",
                "stratum": STRATUM_WORLD,
            }
        )
    )
    assert "error" not in created
    assert created["_provenance"] == {"emitted": True, "records": 2}
    assert created["entity_type"]["name"] == "person"

    child = _run(
        tool.execute(
            {
                "action": "create_entity_type",
                "name": "employee",
                "display_name": "Employee",
                "stratum": STRATUM_WORLD,
                "parent_type": "person",
            }
        )
    )
    assert "error" not in child
    assert child["entity_type"]["parent_type"] == "person"

    # The parent-DAG validator must reject a dangling parent reference.
    rejected = _run(
        tool.execute(
            {
                "action": "create_entity_type",
                "name": "contractor",
                "display_name": "Contractor",
                "parent_type": "no_such_type",
            }
        )
    )
    assert "parent_type" in rejected["error"]

    relationship = _run(
        tool.execute(
            {
                "action": "create_relationship_type",
                "name": "employed_by",
                "display_name": "Employed by",
                "from_entity_type": "employee",
                "to_entity_type": "person",
                "cardinality": "many_to_one",
            }
        )
    )
    assert "error" not in relationship
    assert relationship["relationship_type"]["name"] == "employed_by"


def test_control_material_update_applies(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    """Material definition changes are gated by the operator permission
    rail, not by a model-facing confirm flag."""
    workspace = _ontology_workspace(db_session, project, admin_user)
    conversation = _conversation(db_session, project, admin_user)
    tool = _control_tool(session_factory, project, admin_user, workspace, conversation)

    for name in ("person", "employee"):
        created = _run(
            tool.execute(
                {"action": "create_entity_type", "name": name, "display_name": name.title()}
            )
        )
        assert "error" not in created

    updated = _run(
        tool.execute(
            {
                "action": "update_entity_type",
                "name": "employee",
                "parent_type": "person",
            }
        )
    )
    assert "error" not in updated
    assert updated["entity_type"]["parent_type"] == "person"


def test_control_update_entity_type_promotes_stratum(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    """Promotion to the operational stratum has to actually land.

    ``update_entity_type`` advertises ``stratum`` and reports the row back with
    a ``stratum`` field, so an update that silently discarded it told the agent
    the promotion had succeeded while leaving the type in ``world`` -- and the
    only symptom was an unrelated error much later, when an operation type
    refused to target a world type.

    ``test_entity_type_stratum`` already proves ``update_type_definition``
    honours the field; this asserts the agent call site reaches it, which is
    where the ladder was broken. The committed row is read back rather than
    trusting the payload, because the payload is rendered from the row the
    service returned and cannot distinguish a real write from a dropped one.
    """

    workspace = _ontology_workspace(db_session, project, admin_user)
    conversation = _conversation(db_session, project, admin_user)
    tool = _control_tool(session_factory, project, admin_user, workspace, conversation)

    created = _run(
        tool.execute(
            {"action": "create_entity_type", "name": "shipment", "display_name": "Shipment"}
        )
    )
    assert "error" not in created
    assert created["entity_type"]["stratum"] == STRATUM_WORLD

    promoted = _run(
        tool.execute(
            {
                "action": "update_entity_type",
                "name": "shipment",
                "stratum": STRATUM_OPERATIONAL,
                "operational_config": {
                    "enabled": True,
                    "initial_state": "booked",
                    "states": [
                        {"name": "booked", "display_name": "Booked"},
                        {"name": "delivered", "display_name": "Delivered"},
                    ],
                },
            }
        )
    )
    assert "error" not in promoted
    assert promoted["entity_type"]["stratum"] == STRATUM_OPERATIONAL

    db_session.expire_all()
    assert _entity_type_row(db_session, project, "shipment").stratum == STRATUM_OPERATIONAL

    # The reverse direction too: a type wrongly created operational has to be
    # demotable, or the only remedy is burning the name with a tombstone.
    demoted = _run(
        tool.execute(
            {
                "action": "update_entity_type",
                "name": "shipment",
                "stratum": STRATUM_WORLD,
                "operational_config": {},
            }
        )
    )
    assert "error" not in demoted
    assert demoted["entity_type"]["stratum"] == STRATUM_WORLD
    db_session.expire_all()
    assert _entity_type_row(db_session, project, "shipment").stratum == STRATUM_WORLD


def test_control_update_entity_type_clears_scalar_fields(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    """A scalar the agent set wrong has to be removable.

    ``_optional_text`` folds "" and null onto None, and the service reads None
    as "don't touch", so before ``clear_fields`` was plumbed through there was
    no way to unset ``icon``, ``color`` or ``parent_type`` at all -- the write
    was accepted and the payload came back with the old value still on it.
    """

    workspace = _ontology_workspace(db_session, project, admin_user)
    conversation = _conversation(db_session, project, admin_user)
    tool = _control_tool(session_factory, project, admin_user, workspace, conversation)

    assert "error" not in _run(
        tool.execute({"action": "create_entity_type", "name": "person", "display_name": "Person"})
    )
    created = _run(
        tool.execute(
            {
                "action": "create_entity_type",
                "name": "employee",
                "display_name": "Employee",
                "parent_type": "person",
                "icon": "user",
                "color": "#112233",
            }
        )
    )
    assert "error" not in created
    assert created["entity_type"]["parent_type"] == "person"
    assert created["entity_type"]["icon"] == "user"
    assert created["entity_type"]["color"] == "#112233"

    cleared = _run(
        tool.execute(
            {
                "action": "update_entity_type",
                "name": "employee",
                "parent_type": None,
                "icon": "",
                "color": None,
            }
        )
    )
    assert "error" not in cleared
    assert cleared["entity_type"]["parent_type"] is None
    assert cleared["entity_type"]["icon"] is None
    assert cleared["entity_type"]["color"] is None

    db_session.expire_all()
    row = _entity_type_row(db_session, project, "employee")
    assert row.parent_type is None
    assert row.icon is None
    assert row.color is None

    # Omitting a field still means "leave it alone", not "clear it".
    assert "error" not in _run(
        tool.execute(
            {
                "action": "update_entity_type",
                "name": "employee",
                "icon": "badge",
            }
        )
    )
    untouched = _run(
        tool.execute(
            {
                "action": "update_entity_type",
                "name": "employee",
                "display_name": "Team Member",
            }
        )
    )
    assert untouched["entity_type"]["icon"] == "badge"


def test_control_update_entity_type_refuses_a_rename(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    """``name`` addresses the row on update; it does not write it.

    The field is scope-immutable in the service, so an accepted rename would
    come back showing the old name -- the same "success plus a stale value"
    shape that taught a build session ``stratum`` was immutable. Refuse it and
    say what to do instead.
    """

    workspace = _ontology_workspace(db_session, project, admin_user)
    conversation = _conversation(db_session, project, admin_user)
    tool = _control_tool(session_factory, project, admin_user, workspace, conversation)

    created = _run(
        tool.execute(
            {"action": "create_entity_type", "name": "shipment", "display_name": "Shipment"}
        )
    )
    assert "error" not in created

    refused = _run(
        tool.execute(
            {
                "action": "update_entity_type",
                "type_id": created["entity_type"]["id"],
                "name": "consignment",
                "display_name": "Consignment",
            }
        )
    )
    assert "error" in refused
    # The refusal has to name the migration, not deprecate-and-recreate: a
    # deprecated name keeps its slot in the unique index permanently.
    assert "cannot rename" in refused["error"]
    assert "Migrate" in refused["error"]
    assert "deprecated name stays reserved" in refused["error"]

    # Refused whole: the display_name in the same call must not have landed.
    db_session.expire_all()
    row = _entity_type_row(db_session, project, "shipment")
    assert row.display_name == "Shipment"

    # Addressing the row by its real name still works, and display_name with
    # it, because that is a lookup rather than a rename.
    renamed_label = _run(
        tool.execute(
            {
                "action": "update_entity_type",
                "name": "shipment",
                "display_name": "Consignment",
            }
        )
    )
    assert "error" not in renamed_label
    assert renamed_label["entity_type"]["name"] == "shipment"
    assert renamed_label["entity_type"]["display_name"] == "Consignment"


def test_control_deprecate_and_reactivate_round_trip(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    workspace = _ontology_workspace(db_session, project, admin_user)
    conversation = _conversation(db_session, project, admin_user)
    tool = _control_tool(session_factory, project, admin_user, workspace, conversation)

    created = _run(
        tool.execute({"action": "create_entity_type", "name": "person", "display_name": "Person"})
    )
    assert "error" not in created

    deprecated = _run(tool.execute({"action": "deprecate_entity_type", "name": "person"}))
    assert "error" not in deprecated
    assert deprecated["entity_type"]["deprecated_at"] is not None

    restored = _run(tool.execute({"action": "undeprecate_entity_type", "name": "person"}))
    assert "error" not in restored
    assert restored["entity_type"]["deprecated_at"] is None


def test_control_writes_refuse_a_project_editor(
    db_session: Session,
    session_factory,
    project: Project,
    normal_user: User,
) -> None:
    """Editor is not enough for a definition write; project admin is the bar.

    The Studio used to require a SYSTEM admin here. It gates on project role
    now, because it absorbed the Operations workspace and its project-scoped
    operators, but the ladder still stops short of letting any project member
    rewrite the vocabulary.
    """
    add_member(db_session, project_id=project.id, user_id=normal_user.id, role="editor")
    tool = OntologyWorkspaceControlTool(
        session_factory,
        project.id,
        user_id=normal_user.id,
        auth_user=auth_user(normal_user),
    )

    result = _run(
        tool.execute({"action": "create_entity_type", "name": "person", "display_name": "Person"})
    )
    assert result == {
        "error": (
            "You do not have permission to operate the Data Map control surface in this project"
        )
    }


def test_control_writes_refuse_a_non_member_entirely(
    session_factory,
    project: Project,
    normal_user: User,
) -> None:
    """No membership at all is refused, not silently treated as viewer."""
    tool = OntologyWorkspaceControlTool(
        session_factory,
        project.id,
        user_id=normal_user.id,
        auth_user=auth_user(normal_user),
    )

    result = _run(
        tool.execute({"action": "create_entity_type", "name": "person", "display_name": "Person"})
    )
    assert result == {
        "error": (
            "You do not have permission to operate the Data Map control surface in this project"
        )
    }


def test_a_project_admin_who_is_not_a_system_admin_can_author_the_vocabulary(
    db_session: Session,
    session_factory,
    project: Project,
    normal_user: User,
) -> None:
    """The point of the gate change, pinned.

    Before the merge every Studio write demanded ``AuthUser.is_admin`` -- a
    tenant-wide flag. Folding Operations in under that bar would have locked
    ordinary project owners out of their own project's ontology, so this is
    the case that has to keep working.
    """
    add_member(db_session, project_id=project.id, user_id=normal_user.id, role="admin")
    workspace = _ontology_workspace(db_session, project, normal_user)
    actor = auth_user(normal_user)
    assert not actor.is_admin, "fixture must not be a system admin or this proves nothing"
    tool = OntologyWorkspaceControlTool(
        session_factory,
        project.id,
        user_id=normal_user.id,
        auth_user=actor,
        fallback_workspace_id=str(workspace.id),
    )

    result = _run(
        tool.execute({"action": "create_entity_type", "name": "person", "display_name": "Person"})
    )

    assert "error" not in result, result
    assert result["entity_type"]["name"] == "person"


def test_control_writes_require_an_authenticated_user_object(
    session_factory,
    project: Project,
    normal_user: User,
) -> None:
    """A bare user id is refused before the role check, not after it.

    ``effective_role`` only compares tenants when it is handed an AuthUser, so
    authorization evaluated from a raw id would skip the tenant predicate
    entirely.
    """
    tool = OntologyWorkspaceControlTool(
        session_factory,
        project.id,
        user_id=normal_user.id,
        auth_user=None,
    )

    result = _run(
        tool.execute({"action": "create_entity_type", "name": "person", "display_name": "Person"})
    )
    assert result == {
        "error": ("authenticated user context is required to operate the Data Map control surface")
    }


def test_validation_report_flags_structural_breaks(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    # Insert directly so the report (not the write validators) is exercised:
    # a cycle, a dangling parent, and a relationship with a missing endpoint.
    db_session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="alpha",
            display_name="Alpha",
            parent_type="beta",
        )
    )
    db_session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="beta",
            display_name="Beta",
            parent_type="alpha",
        )
    )
    db_session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="orphan",
            display_name="Orphan",
            parent_type="ghost",
        )
    )
    db_session.add(
        RelationshipTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="works_at",
            display_name="Works at",
            from_entity_type="alpha",
            to_entity_type="missing_company",
            cardinality="many_to_one",
        )
    )
    db_session.commit()

    report = build_ontology_validation_report(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
    )
    codes = {(issue["code"], issue["subject"]) for issue in report["issues"]}
    assert ("parent_cycle", "alpha") in codes
    assert ("parent_cycle", "beta") in codes
    assert ("parent_missing", "orphan") in codes
    assert ("endpoint_missing", "works_at") in codes
    assert report["ok"] is False
    assert report["counts"]["errors"] >= 4

    # The same report is what the agent's validate action returns.
    workspace = _ontology_workspace(db_session, project, admin_user)
    query = QueryOntologyWorkspaceTool(
        session_factory,
        project.id,
        user_id=admin_user.id,
        auth_user=auth_user(admin_user),
        fallback_workspace_id=str(workspace.id),
    )
    via_tool = _run(query.execute({"action": "validate"}))
    assert via_tool["ok"] is False
    assert {(i["code"], i["subject"]) for i in via_tool["issues"]} == codes


def test_query_lists_vocabulary(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    workspace = _ontology_workspace(db_session, project, admin_user)
    db_session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="person",
            display_name="Person",
        )
    )
    db_session.commit()
    query = QueryOntologyWorkspaceTool(
        session_factory,
        project.id,
        user_id=admin_user.id,
        auth_user=auth_user(admin_user),
        fallback_workspace_id=str(workspace.id),
    )

    types = _run(query.execute({"action": "list_entity_types"}))
    assert types["row_count"] == 1
    assert types["rows"][0]["name"] == "person"

    workspaces = _run(query.execute({"action": "list_workspaces"}))
    assert workspaces["row_count"] == 1
    assert workspaces["rows"][0]["name"] == "Data Map"
    assert query.history_token_budget() == 10_000
    assert query.paged_collections()["rows"] == PageSpec(
        path="rows",
        carry_params=(
            "action",
            "workspace_id",
            "include_archived",
            "include_deprecated",
            "include_funnel",
            "stratum",
            "status",
            "target_entity_type",
            "entity_type_name",
        ),
    )


def test_query_pages_vocabulary_without_repeating_rows(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    workspace = _ontology_workspace(db_session, project, admin_user)
    for name in ("organization", "person"):
        db_session.add(
            EntityTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name=name,
                display_name=name.title(),
            )
        )
    db_session.commit()
    query = QueryOntologyWorkspaceTool(
        session_factory,
        project.id,
        user_id=admin_user.id,
        auth_user=auth_user(admin_user),
        fallback_workspace_id=str(workspace.id),
    )

    first = _run(query.execute({"action": "list_entity_types", "limit": 1}))
    second = _run(
        query.execute(
            {
                "action": "list_entity_types",
                "limit": 1,
                "offset": first["next_offset"],
            }
        )
    )

    assert first["has_more"] is True
    assert second["has_more"] is False
    assert first["rows"][0]["name"] != second["rows"][0]["name"]


def test_query_pages_each_operational_model_collection(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = _ontology_workspace(db_session, project, admin_user)
    model = {
        "objects": [{"name": "object-a"}, {"name": "object-b"}],
        "world_types": [{"name": "world-a"}, {"name": "world-b"}],
        "actions": [{"name": "action-a"}, {"name": "action-b"}],
        "edges": [{"name": "edge-a"}, {"name": "edge-b"}],
    }
    monkeypatch.setattr(
        "backend.core.agent.ontology_workspace.query_tool.load_operational_model",
        lambda _session, _project: model,
    )
    query = QueryOntologyWorkspaceTool(
        session_factory,
        project.id,
        user_id=admin_user.id,
        auth_user=auth_user(admin_user),
        fallback_workspace_id=str(workspace.id),
    )

    first = _run(query.execute({"action": "model", "limit": 1}))
    second = _run(query.execute({"action": "model", "limit": 1, "offset": first["next_offset"]}))

    assert first["has_more"] is True
    assert second["has_more"] is False
    assert first["model"]["objects"] == [{"name": "object-a"}]
    assert second["model"]["objects"] == [{"name": "object-b"}]
    assert set(query.paged_collections()) == {
        "rows",
        "model.objects",
        "model.world_types",
        "model.actions",
        "model.edges",
    }


def test_control_merge_property_values_learns_aliases(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    from backend.models.knowledge.ontology_property_definitions import (
        OntologyPropertyDefinition,
    )

    db_session.add(
        OntologyPropertyDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="state",
            value_type="string",
        )
    )
    db_session.commit()
    workspace = _ontology_workspace(db_session, project, admin_user)
    conversation = _conversation(db_session, project, admin_user)
    tool = _control_tool(session_factory, project, admin_user, workspace, conversation)

    merged = _run(
        tool.execute(
            {
                "action": "merge_property_values",
                "property_name": "state",
                "canonical_value": "WI",
                "values": ["wi", "Wisconsin"],
            }
        )
    )
    assert "error" not in merged, merged
    assert merged["aliases_learned"] == 2
    assert merged["_provenance"]["records"] >= 1

    # Unknown property surfaces the module error, not a stack trace.
    missing = _run(
        tool.execute(
            {
                "action": "merge_property_values",
                "property_name": "nope",
                "canonical_value": "x",
                "values": ["y"],
            }
        )
    )
    assert "does not exist" in missing["error"]


def test_query_lists_property_merge_proposals(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    workspace = _ontology_workspace(db_session, project, admin_user)
    query = QueryOntologyWorkspaceTool(
        session_factory,
        project.id,
        user_id=admin_user.id,
        auth_user=auth_user(admin_user),
        fallback_workspace_id=str(workspace.id),
    )
    result = _run(query.execute({"action": "list_property_merge_proposals"}))
    assert result["row_count"] == 0
    assert result["rows"] == []


def test_control_entity_type_geo_binding_places_existing_entities(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    """The agent can put a type on the map, and can see that it is there.

    This is the whole reason the field is on the agent surface. Before it was,
    an agent asked to show entities geographically could neither declare the
    binding nor read one back, so it invented a property named ``location``,
    reported success, and left the map empty with nothing to point at. The
    assertions below are that specific failure: coordinates already in ordinary
    properties, a binding declared afterwards, and a placement row that exists
    because of it.
    """

    workspace = _ontology_workspace(db_session, project, admin_user)
    conversation = _conversation(db_session, project, admin_user)
    tool = _control_tool(session_factory, project, admin_user, workspace, conversation)

    created = _run(
        tool.execute(
            {
                "action": "create_entity_type",
                "name": "facility",
                "display_name": "Facility",
                "stratum": STRATUM_WORLD,
                "properties": LAT_LON_PROPERTIES,
            }
        )
    )
    assert "error" not in created
    # An unbound type reads back as {}, not as a missing key: "not on the map"
    # has to be a fact the agent can observe, not an absence it has to infer.
    assert created["entity_type"]["geo_binding"] == {}

    # Coordinates arrive the way real data does -- in ordinary properties, on
    # entities that exist before anyone declares a binding.
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="facility",
        canonical_name="Plant",
        properties={"latitude": 43.07, "longitude": -89.4},
    )
    db_session.add(entity)
    db_session.commit()
    assert _geo_position(db_session, entity.id) is None

    bound = _run(
        tool.execute(
            {
                "action": "update_entity_type",
                "name": "facility",
                "geo_binding": LAT_LON_BINDING,
            }
        )
    )
    assert "error" not in bound
    assert bound["entity_type"]["geo_binding"] == LAT_LON_BINDING

    # Declaring the binding placed the entity that already existed. No mapping
    # contract, no backfill, no rewrite of the entity's properties.
    placed = _geo_position(db_session, entity.id)
    assert placed is not None
    assert placed.placement_status == PLACEMENT_STATUS_PLACED
    assert placed.lat == pytest.approx(43.07)
    assert placed.lon == pytest.approx(-89.4)

    # ``{}`` is the unbind, and it takes the placement with it.
    unbound = _run(
        tool.execute(
            {
                "action": "update_entity_type",
                "name": "facility",
                "geo_binding": {},
            }
        )
    )
    assert "error" not in unbound
    assert unbound["entity_type"]["geo_binding"] == {}
    assert _geo_position(db_session, entity.id) is None


def test_control_entity_type_geo_binding_rejects_undeclared_property(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    """A binding naming a property the type does not declare must fail loudly.

    Silently accepting it is the exact failure the map cannot report: every
    entity resolves ``missing`` and the operator sees an empty map with no
    error anywhere. The agent surface must not be a way around the validator.
    """

    workspace = _ontology_workspace(db_session, project, admin_user)
    conversation = _conversation(db_session, project, admin_user)
    tool = _control_tool(session_factory, project, admin_user, workspace, conversation)

    rejected = _run(
        tool.execute(
            {
                "action": "create_entity_type",
                "name": "facility",
                "display_name": "Facility",
                "properties": LAT_LON_PROPERTIES,
                "geo_binding": {
                    "kind": "lat_lon",
                    "lat_property": "latitude",
                    "lon_property": "lng",
                },
            }
        )
    )
    assert "lng" in rejected["error"]
    assert (
        db_session.scalars(
            select(EntityTypeDefinition).where(col(EntityTypeDefinition.name) == "facility")
        ).one_or_none()
        is None
    )


def test_control_places_an_over_cap_type_by_paginating(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The whole point of the feature: a type too large to place inline still
    reaches the map, driven entirely from the agent surface.

    The loop is asserted to finish because a paginated pass that stops short is
    the silently-short map the inline cap exists to prevent. The refusal that
    makes the deferred write deliberate is covered separately.
    """

    workspace = _ontology_workspace(db_session, project, admin_user)
    conversation = _conversation(db_session, project, admin_user)
    tool = _control_tool(session_factory, project, admin_user, workspace, conversation)

    entities = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="facility",
            canonical_name=f"Plant {index}",
            properties={"latitude": 43.07, "longitude": -89.4},
        )
        for index in range(5)
    ]
    db_session.add_all(entities)
    db_session.commit()

    monkeypatch.setattr("backend.modules.ontology.geo.writer.GEO_INLINE_PLACEMENT_LIMIT", 1)
    monkeypatch.setattr("backend.modules.ontology.geo.writer.GEO_PLACEMENT_PAGE", 2)

    deferred = _run(
        tool.execute(
            {
                "action": "create_entity_type",
                "name": "facility",
                "display_name": "Facility",
                "properties": LAT_LON_PROPERTIES,
                "geo_binding": LAT_LON_BINDING,
                "defer_geo_placement": True,
            }
        )
    )
    assert "error" not in deferred
    assert deferred["entity_type"]["geo_binding"] == LAT_LON_BINDING
    assert _geo_position(db_session, entities[0].id) is None

    cursor = None
    calls = 0
    while True:
        payload: dict = {"action": "place_entity_type_geometry", "name": "facility"}
        if cursor is not None:
            payload["cursor"] = cursor
        page = _run(tool.execute(payload))
        assert "error" not in page
        calls += 1
        if page["done"]:
            break
        cursor = page["next_cursor"]
        assert cursor is not None
        assert calls < 20, "cursor failed to advance"

    assert calls > 1, "a 2-per-page budget over 5 entities must take several calls"
    for entity in entities:
        db_session.expire(entity)
        assert _geo_position(db_session, entity.id) is not None


def test_control_place_geometry_refuses_an_unbound_type(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    """Placing an unbound type has no meaning, and silently returning done=true
    would tell the agent the map is finished when nothing was ever declared."""

    workspace = _ontology_workspace(db_session, project, admin_user)
    conversation = _conversation(db_session, project, admin_user)
    tool = _control_tool(session_factory, project, admin_user, workspace, conversation)

    _run(
        tool.execute(
            {
                "action": "create_entity_type",
                "name": "facility",
                "display_name": "Facility",
                "properties": LAT_LON_PROPERTIES,
            }
        )
    )
    result = _run(tool.execute({"action": "place_entity_type_geometry", "name": "facility"}))
    assert "no geo_binding" in result["error"]


def test_control_refuses_an_over_cap_binding_that_did_not_ask_to_defer(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Deferring is opt-in, never a silent fallback.

    If an over-cap write quietly deferred, an agent would believe the type was
    on the map the moment the write returned, which is precisely the empty-map
    confusion this feature exists to end. The refusal has to name the route.
    """

    workspace = _ontology_workspace(db_session, project, admin_user)
    conversation = _conversation(db_session, project, admin_user)
    tool = _control_tool(session_factory, project, admin_user, workspace, conversation)

    db_session.add_all(
        [
            Entity(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type="facility",
                canonical_name=f"Plant {index}",
                properties={"latitude": 43.07, "longitude": -89.4},
            )
            for index in range(2)
        ]
    )
    db_session.commit()
    monkeypatch.setattr("backend.modules.ontology.geo.writer.GEO_INLINE_PLACEMENT_LIMIT", 1)

    refused = _run(
        tool.execute(
            {
                "action": "create_entity_type",
                "name": "facility",
                "display_name": "Facility",
                "properties": LAT_LON_PROPERTIES,
                "geo_binding": LAT_LON_BINDING,
            }
        )
    )
    assert "defer_geo_placement=true" in refused["error"]
    assert "place_entity_type_geometry" in refused["error"]
