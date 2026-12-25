"""The agent's ontology read tools read other projects the person can read, on their Main."""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Iterator

import pytest
from sqlmodel import Session

from backend.core.agent.network_traversal import TraverseOntologyTool
from backend.core.agent.network_traversal.refs import resolve_request_ids
from backend.core.agent.ontology_project_argument import UNREADABLE_PROJECT
from backend.core.agent.ontology_query_tool import QueryOntologyTool
from backend.core.auth.base import AuthUser
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import current_project_branch_id, selected_branch_scope
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.permissions import add_member
from backend.tests.api.ontology.test_entity_ref_reads import _delete_row
from backend.tests.support.database_roles import owner_role
from backend.tests.support.merged_entities import make_entities, merge_into

pytestmark = pytest.mark.integration


def _project(db_session: Session, base: Project, name: str, tenant_id=None) -> Project:
    other = Project(
        id=uuid.uuid4(),
        tenant_id=tenant_id or base.tenant_id,
        name=name,
        description="",
        owner_id=base.owner_id,
    )
    with owner_role(db_session):
        db_session.add(other)
        db_session.commit()
    return other


def _tenantless_project(db_session: Session, base: Project) -> Project:
    """A project outside the person's tenant: it belongs to no tenant at all."""

    other = Project(
        id=uuid.uuid4(), tenant_id=None, name="Elsewhere", description="", owner_id=base.owner_id
    )
    with tenant_scope(None), owner_role(db_session):
        db_session.add(other)
        db_session.commit()
    return other


def _entity(
    db_session: Session, project: Project, name: str, entity_type: str = "athlete"
) -> Entity:
    entity = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type=entity_type,
        canonical_name=name,
        aliases=[name],
        properties={},
        mention_count=1,
        context_summary="",
    )
    db_session.add(entity)
    db_session.commit()
    return entity


def _caller(user: User, project: Project) -> AuthUser:
    return AuthUser(
        user_id=str(user.id),
        email=user.email,
        display_name=user.display_name,
        tenant_id=project.tenant_id,
    )


def _tool(db_session: Session, project: Project, user: User, cls=QueryOntologyTool):
    @contextmanager
    def session_factory() -> Iterator[Session]:
        yield db_session

    return cls(session_factory, project.id, user_id=user.id, auth_user=_caller(user, project))


@pytest.fixture(autouse=True)
def _as_the_person(normal_user: User, project: Project, session_factory, monkeypatch):
    """Run each tool as the person in their tenant, the scope row-level security reads."""

    from backend.api.deps import set_session_factory
    from backend.tests.support.database_fixtures import _route_control_sessions_to_test_factory

    set_session_factory(session_factory)
    _route_control_sessions_to_test_factory(monkeypatch)
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(normal_user.id))),
    ):
        yield


@pytest.fixture
def two_projects(db_session: Session, project: Project, normal_user: User):
    other = _project(db_session, project, "Sports")
    add_member(db_session, project_id=project.id, user_id=normal_user.id, role="viewer")
    add_member(db_session, project_id=other.id, user_id=normal_user.id, role="viewer")
    normal_user.tenant_id = project.tenant_id
    db_session.add(normal_user)
    db_session.commit()
    return project, other


@pytest.mark.asyncio
async def test_the_default_is_the_home_project_and_project_id_reads_another(
    db_session: Session, normal_user: User, two_projects
) -> None:
    home, other = two_projects
    _entity(db_session, home, "Home Person", "person")
    _entity(db_session, other, "Foreign Athlete")
    tool = _tool(db_session, home, normal_user)

    default = await tool.execute({})
    foreign = await tool.execute({"project_id": str(other.id)})

    assert [e["name"] for e in default["entities"]] == ["Home Person"]
    assert [e["name"] for e in foreign["entities"]] == ["Foreign Athlete"]
    assert "project_id" in tool.schema()["parameters"]["properties"]


@pytest.mark.asyncio
async def test_every_unreadable_project_gets_the_same_refusal(
    db_session: Session, normal_user: User, project: Project
) -> None:
    add_member(db_session, project_id=project.id, user_id=normal_user.id, role="viewer")
    normal_user.tenant_id = project.tenant_id
    db_session.add(normal_user)
    not_a_member = _project(db_session, project, "Private")
    other_tenant = _tenantless_project(db_session, project)
    tool = _tool(db_session, project, normal_user)

    answers = [
        await tool.execute({"project_id": str(candidate)})
        for candidate in (not_a_member.id, other_tenant.id, uuid.uuid4())
    ]

    assert answers == [UNREADABLE_PROJECT] * 3


@pytest.mark.asyncio
async def test_a_project_of_another_tenant_is_refused_even_to_an_administrator(
    db_session: Session, normal_user: User, project: Project
) -> None:
    other_tenant = _tenantless_project(db_session, project)
    tool = _tool(db_session, project, normal_user)
    # An administrator with no tenant of their own resolves every project, so the
    # tenant boundary has to hold in the tool itself.
    tool._auth_user = AuthUser(
        user_id=str(normal_user.id),
        email=normal_user.email,
        display_name=normal_user.display_name,
        is_admin=True,
    )

    assert await tool.execute({"project_id": str(other_tenant.id)}) == UNREADABLE_PROJECT


@pytest.mark.asyncio
async def test_a_principal_without_an_auth_user_cannot_leave_its_project(
    db_session: Session, normal_user: User, two_projects
) -> None:
    home, other = two_projects

    @contextmanager
    def session_factory() -> Iterator[Session]:
        yield db_session

    tool = QueryOntologyTool(session_factory, home.id, user_id=normal_user.id)

    assert await tool.execute({"project_id": str(other.id)}) == UNREADABLE_PROJECT


@pytest.mark.asyncio
async def test_a_foreign_project_is_read_on_its_main_whatever_branch_is_selected(
    db_session: Session, normal_user: User, two_projects, monkeypatch: pytest.MonkeyPatch
) -> None:
    home, other = two_projects
    _entity(db_session, other, "Foreign Athlete")
    branch = ProjectBranch(
        tenant_id=home.tenant_id,
        project_id=home.id,
        name=f"b-{uuid.uuid4().hex[:6]}",
        clock_at=datetime.now(timezone.utc),
    )
    db_session.add(branch)
    db_session.commit()
    seen: list[uuid.UUID | None] = []
    import backend.core.agent.ontology_query_tool as module

    original = module.agent_page

    def spy(*args, **kwargs):
        seen.append(current_project_branch_id())
        return original(*args, **kwargs)

    monkeypatch.setattr(module, "agent_page", spy)
    tool = _tool(db_session, home, normal_user)

    with selected_branch_scope(branch.id):
        await tool.execute({"project_id": str(other.id)})
        await tool.execute({})

    assert seen == [None, branch.id]


@pytest.mark.asyncio
async def test_list_readable_projects_names_only_the_projects_the_person_reads(
    db_session: Session, normal_user: User, project: Project
) -> None:
    add_member(db_session, project_id=project.id, user_id=normal_user.id, role="viewer")
    normal_user.tenant_id = project.tenant_id
    db_session.add(normal_user)
    hidden = _project(db_session, project, "Hidden")
    db_session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="athlete",
            display_name="Athlete",
        )
    )
    db_session.commit()
    _entity(db_session, project, "Ada")
    tool = _tool(db_session, project, normal_user)

    result = await tool.execute({"list_readable_projects": True})

    assert [p["project_id"] for p in result["projects"]] == [str(project.id)]
    assert str(hidden.id) not in str(result)
    assert result["projects"][0]["entity_types"] == [
        {"entity_type": "athlete", "count": 1, "deprecated": False}
    ]


@pytest.mark.asyncio
async def test_entity_ids_resolve_merges_deletions_and_unknown_ids(
    db_session: Session, normal_user: User, two_projects
) -> None:
    home, other = two_projects
    survivor, merged, gone, live = make_entities(db_session, other, 4)
    merge_into(db_session, other, survivor, merged)
    db_session.commit()
    gone_id, live_id = gone.id, live.id
    _delete_row(db_session, gone_id, successor_id=survivor.id)
    unknown = uuid.uuid4()
    tool = _tool(db_session, home, normal_user)

    result = await tool.execute(
        {
            "project_id": str(other.id),
            "entity_ids": [str(i) for i in (merged.id, gone_id, live_id, unknown)],
        }
    )

    statuses = {ref["requested_id"]: ref for ref in result["refs"]}
    assert statuses[str(merged.id)]["status"] == "redirect"
    assert statuses[str(merged.id)]["entity_id"] == str(survivor.id)
    assert statuses[str(gone_id)]["status"] == "tombstone"
    assert statuses[str(gone_id)]["reason"] == "branch_purged"
    assert statuses[str(live_id)]["status"] == "live"
    assert statuses[str(unknown)]["status"] == "not_found"
    assert {e["id"] for e in result["entities"]} == {str(survivor.id), str(live_id)}


@pytest.mark.asyncio
async def test_entity_ids_are_validated(
    db_session: Session, normal_user: User, two_projects
) -> None:
    home, _ = two_projects
    tool = _tool(db_session, home, normal_user)

    assert "error" in await tool.execute({"entity_ids": ["not-a-uuid"]})
    assert "error" in await tool.execute({"entity_ids": "x"})
    assert "error" in await tool.execute({"entity_ids": [str(uuid.uuid4())] * 51})
    # Duplicates collapse instead of failing.
    assert len((await tool.execute({"entity_ids": [str(uuid.uuid4())] * 3}))["refs"]) == 1


@pytest.mark.asyncio
async def test_traverse_ontology_takes_the_same_project_argument(
    db_session: Session, normal_user: User, project: Project
) -> None:
    add_member(db_session, project_id=project.id, user_id=normal_user.id, role="viewer")
    normal_user.tenant_id = project.tenant_id
    db_session.add(normal_user)
    private = _project(db_session, project, "Private")
    db_session.commit()
    tool = _tool(db_session, project, normal_user, TraverseOntologyTool)

    refused = await tool.execute(
        {"project_id": str(private.id), "start_entity_ids": [str(uuid.uuid4())]}
    )

    assert refused == UNREADABLE_PROJECT
    assert "project_id" in tool.schema()["parameters"]["properties"]


def test_traversal_ids_follow_merges_and_report_deletions(
    db_session: Session, project: Project, two_projects
) -> None:
    from backend.core.agent.network_traversal.engine import TraversalRequest

    survivor, merged, gone = make_entities(db_session, project, 3)
    merge_into(db_session, project, survivor, merged)
    db_session.commit()
    gone_id = gone.id
    _delete_row(db_session, gone_id)
    request = TraversalRequest(
        start_entity_ids=(merged.id, gone_id),
        target_entity_ids=(survivor.id,),
        relationship_types=(),
        direction="both",
        max_hops=2,
        max_nodes=10,
    )

    resolved, refs = resolve_request_ids(
        db_session, project_id=project.id, tenant_id=project.tenant_id, request=request
    )

    assert resolved.start_entity_ids == (survivor.id,)
    assert resolved.target_entity_ids == (survivor.id,)
    by_status = {ref["status"]: ref for ref in refs}
    assert by_status["redirect"]["entity_id"] == str(survivor.id)
    assert by_status["tombstone"]["requested_id"] == str(gone_id)


def _withhold_from_agents(db_session: Session, project: Project, *entity_ids: uuid.UUID) -> None:
    """Restrict records for the agent operation only; reads stay open."""

    from backend.tests.support.guest_access import define_dimension, restrict_operation

    defined = define_dimension(db_session, project, "team", ["staff"])
    for entity_id in entity_ids:
        restrict_operation(db_session, defined, "entity", entity_id, "agent", "staff")
    db_session.commit()


@pytest.mark.asyncio
async def test_refs_never_name_a_record_the_agent_may_not_read(
    db_session: Session, normal_user: User, two_projects
) -> None:
    home, other = two_projects
    survivor, merged, hidden, gone, successor = make_entities(db_session, other, 5)
    merge_into(db_session, other, survivor, merged)
    db_session.commit()
    survivor_id, merged_id, hidden_id = survivor.id, merged.id, hidden.id
    gone_id, successor_id = gone.id, successor.id
    _delete_row(db_session, gone_id, successor_id=successor_id)
    _withhold_from_agents(db_session, other, hidden_id, survivor_id, successor_id)
    tool = _tool(db_session, home, normal_user)

    result = await tool.execute(
        {
            "project_id": str(other.id),
            "entity_ids": [str(i) for i in (hidden_id, merged_id, gone_id)],
        }
    )

    refs = {ref["requested_id"]: ref for ref in result["refs"]}
    # A requested id the agent may not read is not found.
    assert refs[str(hidden_id)] == {"requested_id": str(hidden_id), "status": "not_found"}
    # A redirect to a survivor the agent may not read is not found, and names no survivor.
    assert refs[str(merged_id)] == {"requested_id": str(merged_id), "status": "not_found"}
    # A tombstone keeps its reason but drops a successor the agent may not read.
    assert refs[str(gone_id)]["status"] == "tombstone"
    assert refs[str(gone_id)]["successor_id"] is None
    assert str(survivor_id) not in str(result) and str(successor_id) not in str(result)
    assert result["entities"] == []


def test_traversal_refs_never_name_a_record_the_agent_may_not_read(
    db_session: Session, project: Project, two_projects
) -> None:
    from backend.core.agent.network_traversal.engine import TraversalRequest

    survivor, merged, gone, successor = make_entities(db_session, project, 4)
    merge_into(db_session, project, survivor, merged)
    db_session.commit()
    survivor_id, merged_id, gone_id, successor_id = survivor.id, merged.id, gone.id, successor.id
    _delete_row(db_session, gone_id, successor_id=successor_id)
    _withhold_from_agents(db_session, project, survivor_id, successor_id)
    request = TraversalRequest(
        start_entity_ids=(merged_id, gone_id),
        target_entity_ids=(),
        relationship_types=(),
        direction="both",
        max_hops=2,
        max_nodes=10,
    )

    resolved, refs = resolve_request_ids(
        db_session, project_id=project.id, tenant_id=project.tenant_id, request=request
    )

    # The hidden survivor is not substituted: the merged id stays as asked and names nothing.
    assert merged_id in resolved.start_entity_ids
    assert survivor_id not in resolved.start_entity_ids
    assert str(survivor_id) not in str(refs) and str(successor_id) not in str(refs)
    tombstone = next(ref for ref in refs if ref["status"] == "tombstone")
    assert tombstone["successor_id"] is None
