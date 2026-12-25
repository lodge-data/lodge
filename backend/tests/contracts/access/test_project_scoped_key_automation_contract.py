"""A project-scoped key authors automation only inside its project.

Functions, managed pipelines, agent tasks, and tabular mappings are gated on a
tenant capability. ``require_project_confined_tenant_capability`` admits a
project-scoped key on its OWNER's tenant authority, which is safe only because
each such route then confines the request to one project. This file pins both
halves: the gate appears only on routes that prove a project boundary, and a key
granted one project is refused on another project's automation even though its
owner administers the tenant and owns both projects.
"""

from __future__ import annotations

import ast
import json
import pathlib
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.tests.contracts.access.automation_world import (
    FUNCTION_SOURCE,
    AutomationWorld,
)
from backend.tests.contracts.access.project_key_helpers import (
    ALL_PUBLIC_SCOPES,
    RequestBuilder,
    assert_confined,
    call,
    issue_key,
)

pytestmark = pytest.mark.integration

_REPO_ROOT = pathlib.Path(__file__).resolve().parents[4]
_CONFINED_GATE = "require_project_confined_tenant_capability"


def _confined_gate_routes() -> set[str]:
    found: set[str] = set()
    for path in sorted((_REPO_ROOT / "backend/api").rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text())):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for default in [*node.args.defaults, *node.args.kw_defaults]:
                inner = default.args[0] if isinstance(default, ast.Call) and default.args else None
                if (
                    isinstance(inner, ast.Call)
                    and getattr(inner.func, "id", None) == _CONFINED_GATE
                ):
                    found.add(f"{path.relative_to(_REPO_ROOT)}:{node.name}")
    return found


def test_confined_tenant_gate_only_guards_project_confined_routes() -> None:
    inventory = json.loads(
        (_REPO_ROOT / "backend/tests/contracts/architecture/api_surface_inventory.json").read_text()
    )
    requirements = {
        f"{entry['module']}:{entry['function']}": entry["requirements"]
        for entry in inventory.values()
    }
    routes = _confined_gate_routes()
    assert routes, f"{_CONFINED_GATE} is unused; delete it"
    unconfined = sorted(route for route in routes if "project_access" not in requirements[route])
    assert not unconfined, (
        f"{_CONFINED_GATE} admits a project-scoped key on its owner's tenant authority; "
        f"these routes do not prove a project boundary: {unconfined}"
    )


_CASES = [
    pytest.param(
        lambda r: ("GET", f"/api/ontology/functions?project_id={r['project']}", None),
        True,
        id="functions.list",
    ),
    pytest.param(
        lambda r: (
            "POST",
            "/api/ontology/functions",
            {"project_id": str(r["project"]), "name": "rank", "source_code": FUNCTION_SOURCE},
        ),
        True,
        id="functions.create",
    ),
    pytest.param(
        lambda r: (
            "PATCH",
            f"/api/ontology/functions/{r['function']}/source",
            {"source_code": FUNCTION_SOURCE},
        ),
        True,
        id="functions.source",
    ),
    pytest.param(
        lambda r: ("POST", f"/api/ontology/functions/{r['function']}/dry-run", {}),
        True,
        id="functions.dry_run",
    ),
    pytest.param(
        lambda r: ("PATCH", f"/api/ontology/functions/{r['function']}", None),
        True,
        id="functions.archive",
    ),
    pytest.param(
        lambda r: ("GET", f"/api/ontology/functions/by-definition/{r['definition']}", None),
        True,
        id="functions.by_definition",
    ),
    pytest.param(
        lambda r: ("GET", f"/api/admin/pipelines/definitions?project_id={r['project']}", None),
        True,
        id="pipelines.list",
    ),
    pytest.param(
        lambda r: ("GET", f"/api/admin/pipelines/definitions/{r['definition']}", None),
        True,
        id="pipelines.get",
    ),
    pytest.param(
        lambda r: (
            "PATCH",
            f"/api/admin/pipelines/definitions/{r['definition']}",
            {"description": "Updated by the agent."},
        ),
        True,
        id="pipelines.patch",
    ),
    pytest.param(
        lambda r: ("GET", f"/api/admin/pipelines/definitions/{r['definition']}/versions", None),
        True,
        id="pipelines.versions",
    ),
    pytest.param(
        lambda r: ("POST", f"/api/admin/pipelines/definitions/{r['definition']}/pause", None),
        True,
        id="pipelines.pause",
    ),
    pytest.param(
        lambda r: ("POST", f"/api/admin/pipelines/definitions/{r['definition']}/resume", None),
        True,
        id="pipelines.resume",
    ),
    pytest.param(
        lambda r: ("POST", f"/api/admin/pipelines/connectors/{r['connector']}/base", None),
        False,
        id="pipelines.connector_base",
    ),
    pytest.param(
        lambda r: (
            "POST",
            f"/api/admin/pipelines/definitions/{r['definition']}/runs",
            {"trigger_key": "manual"},
        ),
        True,
        id="runs.start",
    ),
    pytest.param(
        lambda r: ("GET", f"/api/admin/pipelines/runs?project_id={r['project']}", None),
        True,
        id="runs.list",
    ),
    pytest.param(
        lambda r: ("GET", f"/api/admin/pipelines/runs?definition_id={r['definition']}", None),
        True,
        id="runs.list_by_definition",
    ),
    pytest.param(
        lambda r: ("GET", f"/api/admin/pipelines/runs/{r['run']}", None), True, id="runs.get"
    ),
    pytest.param(
        lambda r: ("GET", f"/api/admin/pipelines/runs/{r['run']}/events", None),
        True,
        id="runs.events",
    ),
    pytest.param(
        lambda r: ("POST", f"/api/admin/pipelines/runs/{r['run']}/cancel", None),
        True,
        id="runs.cancel",
    ),
    pytest.param(
        lambda r: ("GET", f"/api/admin/pipelines/agent-tasks?project_id={r['project']}", None),
        True,
        id="agent_tasks.list",
    ),
    pytest.param(
        lambda r: (
            "POST",
            "/api/admin/pipelines/agent-tasks",
            {"project_id": str(r["project"]), "name": "follow up", "goal_prompt": "Follow up."},
        ),
        True,
        id="agent_tasks.create",
    ),
    pytest.param(
        lambda r: ("GET", f"/api/admin/pipelines/agent-tasks/{r['task']}", None),
        True,
        id="agent_tasks.get",
    ),
    pytest.param(
        lambda r: (
            "PATCH",
            f"/api/admin/pipelines/agent-tasks/{r['task']}",
            {"stop_condition": "Every lead is triaged."},
        ),
        True,
        id="agent_tasks.patch",
    ),
    pytest.param(
        lambda r: ("GET", f"/api/tables/{r['table']}/ontology/profile", None),
        True,
        id="tabular.profile_get",
    ),
    pytest.param(
        lambda r: ("POST", f"/api/tables/{r['table']}/ontology/profile", None),
        False,
        id="tabular.profile_create",
    ),
    pytest.param(
        lambda r: ("GET", f"/api/tables/{r['table']}/ontology/aggregation-options", None),
        False,
        id="tabular.aggregation_options",
    ),
    pytest.param(
        lambda r: ("GET", f"/api/projects/{r['project']}/ontology/tabular/mappings", None),
        True,
        id="tabular.mappings_list",
    ),
    pytest.param(
        lambda r: (
            "POST",
            f"/api/projects/{r['project']}/ontology/tabular/mappings",
            {"datatable_id": str(r["table"]), "mapping_config": {"entity_type": "lead"}},
        ),
        False,
        id="tabular.mappings_create",
    ),
    pytest.param(
        lambda r: (
            "GET",
            f"/api/projects/{r['project']}/ontology/tabular/materialization-runs",
            None,
        ),
        True,
        id="tabular.project_runs",
    ),
    pytest.param(
        lambda r: ("GET", f"/api/ontology/tabular/mappings/{r['mapping']}", None),
        True,
        id="tabular.mapping_get",
    ),
    pytest.param(
        lambda r: ("POST", f"/api/ontology/tabular/mappings/{r['mapping']}/materialize", {}),
        False,
        id="tabular.materialize",
    ),
    pytest.param(
        lambda r: ("GET", f"/api/ontology/tabular/mappings/{r['mapping']}/runs", None),
        True,
        id="tabular.mapping_runs",
    ),
    pytest.param(
        lambda r: (
            "GET",
            f"/api/ontology/tabular/materialization-runs/{r['materialization']}",
            None,
        ),
        True,
        id="tabular.materialization_get",
    ),
    pytest.param(
        lambda r: (
            "POST",
            f"/api/ontology/tabular/materialization-runs/{r['materialization']}/cancel",
            None,
        ),
        False,
        id="tabular.materialization_cancel",
    ),
]


@pytest.mark.parametrize(("build", "control"), _CASES)
def test_project_scoped_key_is_denied_outside_its_project(
    client: TestClient, automation_world: AutomationWorld, build: RequestBuilder, control: bool
) -> None:
    world = automation_world
    assert_confined(
        client, world.token, build, granted=world.granted, other=world.other, control=control
    )


def _member_owned_project(session: Session) -> tuple[User, Project]:
    member = User(
        email=f"owner-{uuid.uuid4().hex[:8]}@test.local",
        display_name="owner",
        is_admin=False,
        is_active=True,
    )
    session.add(member)
    session.commit()
    owned = Project(name="Member project", owner_id=member.id)
    session.add(owned)
    session.commit()
    return member, owned


def test_owner_without_the_tenant_capability_gives_the_key_none(
    client: TestClient, db_session: Session
) -> None:
    """Owning the project is not enough: the key never exceeds its owner's tenant authority."""
    member, owned = _member_owned_project(db_session)
    token = issue_key(db_session, member, [owned.id], ALL_PUBLIC_SCOPES)

    response = call(client, token, ("GET", f"/api/ontology/functions?project_id={owned.id}", None))

    assert response.status_code == 403, response.text


def test_owner_tenant_grant_reaches_the_key_inside_its_project(
    client: TestClient, db_session: Session
) -> None:
    from backend.tests.api.access.test_project_scoped_key_cannot_administer_tenant import (
        _seed_tenant_admin_grant,
    )

    member, owned = _member_owned_project(db_session)
    _seed_tenant_admin_grant(db_session, member)
    token = issue_key(db_session, member, [owned.id], ALL_PUBLIC_SCOPES)

    response = call(client, token, ("GET", f"/api/ontology/functions?project_id={owned.id}", None))
    assert response.status_code == 200, response.text
    # And still nothing tenant-wide.
    assert call(client, token, ("GET", "/api/admin/users", None)).status_code == 403
