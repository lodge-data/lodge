"""Agent tools admit assets and records through the canonical access model.

An agent works for one person. Row-level security hides what that person may
not read, and the ``agent`` operation decides what their agent may use. A
caller who cannot see every tuple of a project keeps only the governed tools.
"""

from __future__ import annotations

import asyncio
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, col, select

from backend.core.agent.asset_access import admitted_agent_page
from backend.core.agent.authorized_tools import AuthorizedTool
from backend.core.agent.materialize_tool import MaterializeOntologyRecordsTool
from backend.core.agent.project_sql_query_tool import QueryProjectSqlTool
from backend.core.agent.spreadsheet import QuerySpreadsheetWorkspaceTool
from backend.core.auth.base import AuthUser
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.models.tables.spreadsheets import SpreadsheetWorkspace
from backend.modules.assets import AssetKind
from backend.modules.permissions.unrestricted_reads import unrestricted_project_read
from backend.tests.api.ontology.test_entity_temporal_properties import _seed_types
from backend.tests.contracts.agent.test_access_role_boundaries import _caller
from backend.tests.support.guest_access import (
    define_dimension,
    grant_principal,
    restrict_entity,
    restrict_operation,
    restrict_record,
)
from backend.tests.support.isolated_reader_fixtures import (
    db_session as db_session,
)
from backend.tests.support.isolated_reader_fixtures import (
    engine as engine,
)
from backend.tests.support.isolated_reader_fixtures import (
    owner_engine as owner_engine,
)
from backend.tests.support.isolated_reader_fixtures import (
    reader_database_template as reader_database_template,
)
from backend.tests.support.isolated_reader_fixtures import (
    reader_database_url as reader_database_url,
)
from backend.tests.support.isolated_reader_fixtures import (
    reader_redis as reader_redis,
)

pytestmark = [pytest.mark.contract, pytest.mark.usefixtures("reader_redis")]

_AGENT_READER = [
    "project.read",
    "ontology.data.read",
    "asset.read.metadata",
    "asset.read.content",
    "agent.use",
    "agent.tool.read",
]


def _workspace(session: Session, project: Project, name: str) -> SpreadsheetWorkspace:
    row = SpreadsheetWorkspace(
        project_id=project.id, name=name, data_source_kind="blank", state_json={}
    )
    session.add(row)
    session.flush()
    session.expunge(row)
    return row


def _grant(session: Session, defined, user: User) -> None:
    grant_principal(session, defined, AccessPrincipal("user", str(user.id)), "staff")
    session.commit()


def _headers(user: User) -> dict[str, str]:
    from backend.core.auth.tokens import issue_token_pair

    return {"Authorization": f"Bearer {issue_token_pair(user).access_token}"}


def _snapshots(client: TestClient, user: User, workspace_id: uuid.UUID):
    return client.get(
        "/api/workspace-snapshots",
        params={"workspace_kind": "spreadsheet", "workspace_id": str(workspace_id)},
        headers=_headers(user),
    )


def _query_tool(session_factory, project: Project, user: User, caller: AuthUser):
    return QuerySpreadsheetWorkspaceTool(
        session_factory, project.id, user_id=user.id, auth_user=caller
    )


def _execute(tool, project: Project, user: User, arguments: dict):
    with tenant_scope(project.tenant_id), principal_scope(AccessPrincipal("user", str(user.id))):
        return asyncio.run(tool.execute(arguments))


def test_agent_only_restriction_hides_the_asset_from_the_agent_not_the_person(
    client: TestClient,
    db_session: Session,
    session_factory,
    project: Project,
    normal_user: User,
) -> None:
    caller = _caller(db_session, project, normal_user, _AGENT_READER)
    workspace = _workspace(db_session, project, "Agent restricted")
    defined = define_dimension(db_session, project, "team", ["staff"])
    restrict_operation(db_session, defined, "spreadsheet_workspace", workspace.id, "agent", "staff")
    db_session.commit()

    page = client.get(f"/api/spreadsheet-workspaces/{workspace.id}", headers=_headers(normal_user))
    assert page.status_code == 200, page.text
    assert _snapshots(client, normal_user, workspace.id).status_code == 200

    tool = _query_tool(session_factory, project, normal_user, caller)
    read = {"action": "read", "workspace_id": str(workspace.id)}
    assert _execute(tool, project, normal_user, {"action": "list"})["rows"] == []
    assert _execute(tool, project, normal_user, read) == {
        "error": f"spreadsheet workspace {workspace.id} not found"
    }

    _grant(db_session, defined, normal_user)
    assert _execute(tool, project, normal_user, read)["id"] == str(workspace.id)


def test_read_restricted_asset_is_refused_until_the_person_is_entitled(
    client: TestClient,
    db_session: Session,
    session_factory,
    project: Project,
    normal_user: User,
) -> None:
    caller = _caller(db_session, project, normal_user, _AGENT_READER)
    workspace = _workspace(db_session, project, "Staff only")
    defined = define_dimension(db_session, project, "team", ["staff"])
    restrict_record(db_session, defined, "spreadsheet_workspaces", workspace.id, "staff")
    db_session.commit()
    tool = _query_tool(session_factory, project, normal_user, caller)
    read = {"action": "read", "workspace_id": str(workspace.id)}

    assert _snapshots(client, normal_user, workspace.id).status_code == 404
    assert _execute(tool, project, normal_user, {"action": "list"})["rows"] == []
    assert "error" in _execute(tool, project, normal_user, read)

    _grant(db_session, defined, normal_user)
    assert _snapshots(client, normal_user, workspace.id).status_code == 200
    listing = _execute(tool, project, normal_user, {"action": "list"})
    assert [row["id"] for row in listing["rows"]] == [str(workspace.id)]
    assert _execute(tool, project, normal_user, read)["id"] == str(workspace.id)


def test_partially_visible_project_refuses_raw_sql_and_unfiltered_tools(
    db_session: Session,
    session_factory,
    project: Project,
    normal_user: User,
) -> None:
    caller = _caller(db_session, project, normal_user, _AGENT_READER)
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Hidden person",
        properties={},
    )
    db_session.add(entity)
    db_session.flush()
    defined = define_dimension(db_session, project, "team", ["staff"])
    restrict_entity(db_session, defined, entity.id, "staff")
    _workspace(db_session, project, "Open workbook")
    db_session.commit()
    sql = QueryProjectSqlTool(session_factory, project.id, [], user_id=normal_user.id)
    statement = {"action": "sql", "sql": "SELECT count(*) AS n FROM ontology_entities"}
    wrapped = AuthorizedTool(
        _query_tool(session_factory, project, normal_user, caller),
        session_factory=session_factory,
        project_id=project.id,
        caller=caller,
    )

    refused = asyncio.run(sql.execute(statement))
    assert refused == {"error": "Permission denied: use governed queries for restricted data."}
    assert asyncio.run(wrapped.execute({"action": "list"})) == {
        "error": "Permission denied for this project tool."
    }

    _grant(db_session, defined, normal_user)
    assert "error" not in asyncio.run(sql.execute(statement))
    assert asyncio.run(wrapped.execute({"action": "list"}))["row_count"] == 1


def test_agent_only_restriction_makes_the_project_partially_visible(
    db_session: Session, project: Project, normal_user: User
) -> None:
    from backend.core.authz.resolver import resolve_project_authz

    caller = _caller(db_session, project, normal_user, _AGENT_READER)
    workspace = _workspace(db_session, project, "Agent restricted")
    defined = define_dimension(db_session, project, "team", ["staff"])
    restrict_operation(db_session, defined, "spreadsheet_workspace", workspace.id, "agent", "staff")
    db_session.commit()

    def unrestricted() -> bool:
        authz = resolve_project_authz(db_session, project.id, caller)
        assert authz is not None
        return unrestricted_project_read(
            db_session, project_id=project.id, caller=caller, authz=authz
        )

    assert unrestricted() is False
    _grant(db_session, defined, normal_user)
    assert unrestricted() is True


def test_refused_rows_never_shorten_an_agent_page(
    db_session: Session, project: Project, normal_user: User
) -> None:
    caller = _caller(db_session, project, normal_user, _AGENT_READER)
    first, denied, last = (_workspace(db_session, project, name) for name in ("a", "b", "c"))
    defined = define_dimension(db_session, project, "team", ["staff"])
    restrict_operation(db_session, defined, "spreadsheet_workspace", denied.id, "agent", "staff")
    db_session.commit()
    statement = (
        select(SpreadsheetWorkspace)
        .where(SpreadsheetWorkspace.project_id == project.id)
        .order_by(col(SpreadsheetWorkspace.name))
    )

    def page(offset: int):
        return admitted_agent_page(
            db_session,
            project_id=project.id,
            asset_kind=AssetKind.SPREADSHEET_WORKSPACE,
            statement=statement,
            user=caller,
            limit=1,
            offset=offset,
        )

    opening = page(0)
    assert ([row.id for row in opening.rows], opening.has_more) == ([first.id], True)
    closing = page(opening.next_offset)
    assert ([row.id for row in closing.rows], closing.has_more) == ([last.id], False)


def test_materialize_hints_never_name_a_record_the_agent_may_not_use(
    db_session: Session,
    session_factory,
    project: Project,
    normal_user: User,
) -> None:
    caller = _caller(
        db_session,
        project,
        normal_user,
        [*_AGENT_READER, "ontology.data.write", "agent.tool.write"],
    )
    _seed_types(db_session, project)
    sealed = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name="Sealed Holdings",
    )
    db_session.add(sealed)
    db_session.flush()
    defined = define_dimension(db_session, project, "team", ["staff"])
    restrict_operation(db_session, defined, "entity", sealed.id, "agent", "staff")
    db_session.commit()
    tool = MaterializeOntologyRecordsTool(session_factory, project.id, user_id=normal_user.id)

    def hint_targets(name: str) -> set[str]:
        with (
            tenant_scope(project.tenant_id),
            principal_scope(AccessPrincipal("user", caller.user_id)),
        ):
            result = asyncio.run(
                tool.execute(
                    {
                        "entities": [
                            {
                                "type": "person",
                                "name": name,
                                "properties": {"employer": "Sealed Holdings"},
                            }
                        ]
                    }
                )
            )
        assert result["ok"] is True, result
        return {match["entity_id"] for hint in result["hints"] for match in hint["matches"]}

    assert str(sealed.id) not in hint_targets("Ada")
    _grant(db_session, defined, normal_user)
    assert str(sealed.id) in hint_targets("Grace")
