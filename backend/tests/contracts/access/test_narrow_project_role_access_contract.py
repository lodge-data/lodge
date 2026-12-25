"""Sacred contract: opening a project means holding project.read, not a built-in role.

A tenant-authored project role may be narrower than ``viewer``. A field sales
rep's role deliberately lacks ``asset.read.content`` so they cannot open raw
DataTables, yet it holds the operation, entity and agent capabilities their work
needs. Such a caller must reach every route those capabilities cover, and only
those: the DataTable routes stay a 404, a role without ``project.read`` opens
nothing, and the built-in roles keep exactly the access they had.

The static half pins the mechanism. ``verify_project_access`` admits anyone whose
grant includes ``project.read``, so a route that relies on it alone would open to
every narrow role. Each call therefore either names the capability its route
needs (``capability=``) or sits next to another capability gate that does.
"""

from __future__ import annotations

import ast
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

import backend.core.auth.tokens as tokens
from backend.api.auth.tenant_capabilities import TENANT_CAPABILITY_GATES
from backend.core.auth.project_access import visible_project_ids
from backend.core.authz.capabilities import KNOWN_CAPABILITIES
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    EntityTypeDefinition,
)
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.permissions.role_definitions import create_role
from backend.modules.permissions.role_lookup import role_row_for_key
from backend.tests.contracts.access.production_sources import (
    REPO_ROOT,
    production_python_files,
)

pytestmark = pytest.mark.contract

FIELD_REP_CAPABILITIES = [
    "project.read",
    "project.member.read",
    "asset.read.metadata",
    "ontology.schema.read",
    "ontology.workspace.read",
    "ontology.data.read",
    "operation.type.read",
    "operation.run.read",
    "app.read",
    "agent.use",
    "agent.tool.read",
    "model.read",
    "ontology.data.write",
    "asset.write.content",
    "operation.run.propose",
    "operation.run.execute",
]
# Everything the rep holds that reads, minus the one that opens the project.
NO_PROJECT_READ_CAPABILITIES = [
    "operation.type.read",
    "operation.run.read",
    "ontology.data.read",
    "asset.read.metadata",
]

_SPECIFIC_GATES = frozenset(
    {"verify_project_capability", "verify_asset_capability", "require_project_capabilities"}
    | TENANT_CAPABILITY_GATES
)


def _call_name(node: ast.Call) -> str | None:
    return getattr(node.func, "id", None) or getattr(node.func, "attr", None)


def _known_capability_expression(node: ast.AST | None) -> bool:
    if isinstance(node, ast.Constant):
        return isinstance(node.value, str) and node.value in KNOWN_CAPABILITIES
    if isinstance(node, ast.IfExp):
        return _known_capability_expression(node.body) and _known_capability_expression(node.orelse)
    return False


@pytest.mark.parametrize(
    "expression,expected",
    [
        ("'asset.read.content'", True),
        ("'asset.write.content' if mode == 'write' else 'asset.read.content'", True),
        ("'model.read' if outer else ('asset.read.content' if inner else 'agent.use')", True),
        ("'unknown.capability'", False),
        ("None", False),
        ("capability", False),
        ("get_capability()", False),
        ("'asset.read.content' if mode else None", False),
        ("'asset.read.content' if mode else 'unknown.capability'", False),
        ("'asset.read.content' if mode else capability", False),
        ("'asset.read.content' if outer else ('model.read' if inner else None)", False),
    ],
)
def test_capability_choices_accept_only_known_literal_leaves(expression, expected):
    assert _known_capability_expression(ast.parse(expression, mode="eval").body) is expected


def test_every_project_access_check_names_what_its_route_needs() -> None:
    offenders: list[str] = []
    for path in production_python_files():
        source = path.read_text(encoding="utf-8")
        if "verify_project_access" not in source:
            continue
        for fn in ast.walk(ast.parse(source)):
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            calls = [node for node in ast.walk(fn) if isinstance(node, ast.Call)]
            if any(_call_name(call) in _SPECIFIC_GATES for call in calls):
                continue
            for call in calls:
                if _call_name(call) != "verify_project_access":
                    continue
                named = next((kw.value for kw in call.keywords if kw.arg == "capability"), None)
                if not _known_capability_expression(named):
                    rel = path.relative_to(REPO_ROOT)
                    offenders.append(f"{rel}:{call.lineno} {fn.name}")
    assert not offenders, (
        "verify_project_access alone admits any grant holding project.read, so these "
        "calls would open their routes to every narrow custom role. Pass the literal "
        "capability the route needs as capability=..., or gate the function with "
        f"verify_project_capability: {offenders}"
    )


class World:
    def __init__(self, session: Session, project: Project, admin: User) -> None:
        self.session = session
        self.project = project
        self.admin = admin
        session.add(
            EntityTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name="account",
                display_name="Account",
                stratum=STRATUM_OPERATIONAL,
                operational_config={
                    "enabled": True,
                    "initial_state": "open",
                    "states": [{"name": "open", "display_name": "Open"}],
                },
            )
        )
        self.entity = Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="account",
            canonical_name="Corner Market",
            properties={"region": "north"},
        )
        self.table = DataTable(
            tenant_id=project.tenant_id,
            project_id=project.id,
            display_name="Order history",
            pg_table_name=f"dt_{uuid.uuid4().hex[:8]}",
            columns=[{"name": "unit_cost", "type": "NUMERIC"}],
            row_count=1,
        )
        session.add_all([self.entity, self.table])
        session.flush()
        self.rep = self.member("rep", self._role("field_rep", FIELD_REP_CAPABILITIES))
        self.no_read = self.member("no-read", self._role("no_read", NO_PROJECT_READ_CAPABILITIES))
        self.builtin = {
            key: self.member(
                key,
                role_row_for_key(
                    session, key=key, tenant_id=project.tenant_id, project_id=project.id
                ).id,
            )
            for key in ("viewer", "editor", "admin")
        }
        session.commit()

    def _role(self, key: str, capabilities: list[str]) -> uuid.UUID:
        role = create_role(
            self.session,
            tenant_id=self.project.tenant_id,
            project_id=self.project.id,
            key=key,
            name=key.replace("_", " ").title(),
            capabilities=capabilities,
            actor_capabilities=frozenset(KNOWN_CAPABILITIES),
        )
        self.session.flush()
        return role.id

    def member(self, label: str, role_id: uuid.UUID) -> User:
        user = User(
            tenant_id=self.project.tenant_id,
            email=f"{label}-{uuid.uuid4().hex[:8]}@narrow-role.test",
            display_name=label,
            hashed_password="x",
            is_active=True,
        )
        self.session.add(user)
        self.session.flush()
        self.session.add(
            ProjectMember(
                tenant_id=self.project.tenant_id,
                project_id=self.project.id,
                user_id=user.id,
                role_id=role_id,
                added_by=self.admin.id,
            )
        )
        self.session.flush()
        return user


def _as(user: User) -> dict[str, str]:
    return {"Authorization": f"Bearer {tokens.issue_token_pair(user).access_token}"}


@pytest.fixture
def world(db_session: Session, project: Project, admin_user: User) -> World:
    return World(db_session, project, admin_user)


def _operation_type(client: TestClient, world: World) -> str:
    response = client.post(
        "/api/ontology/operation-types",
        json={
            "project_id": str(world.project.id),
            "name": "log_visit",
            "display_name": "Log visit",
            "target_entity_type": "account",
            "execution_adapter": "noop",
            # No required_role: the authored default, editor, is what a field
            # role meets by holding a run capability.
            "approval_policy": {"requires_approval": False, "allow_auto_execute": True},
            "effect_schema": {
                "version": 1,
                "effects": [
                    {
                        "kind": "update_target_properties",
                        "properties": {"last_visit": {"parameter": "note"}},
                    }
                ],
            },
        },
        headers=_as(world.admin),
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _reads(world: World) -> list[str]:
    project_id = world.project.id
    return [
        f"/api/ontology/operation-types?project_id={project_id}",
        f"/api/ontology/operation-runs?project_id={project_id}",
        f"/api/ontology/entities/{world.entity.id}",
        f"/api/projects/{project_id}/entitlements",
    ]


def test_a_narrow_role_reaches_what_its_capabilities_cover(
    client: TestClient, world: World
) -> None:
    type_id = _operation_type(client, world)

    for path in _reads(world):
        response = client.get(path, headers=_as(world.rep))
        assert response.status_code == 200, (path, response.text)

    created = client.post(
        "/api/ontology/operation-runs",
        json={
            "operation_type_id": type_id,
            "target_entity_id": str(world.entity.id),
            "parameters": {"note": "Restocked the cooler"},
            "execute": True,
        },
        headers=_as(world.rep),
    )
    assert created.status_code == 201, created.text
    assert created.json()["status"] == "succeeded", created.text

    listed = client.get(
        f"/api/ontology/operation-runs?project_id={world.project.id}", headers=_as(world.rep)
    )
    assert [run["id"] for run in listed.json()] == [created.json()["id"]]


def test_a_narrow_role_still_cannot_open_raw_tables(client: TestClient, world: World) -> None:
    table_id = world.table.id
    for path in (
        f"/api/tables/{table_id}/preview",
        f"/api/tables/{table_id}/columns/unit_cost/stats",
        f"/api/tables/{table_id}/source-row?row_key=1",
        f"/api/tables/{table_id}/versions/{uuid.uuid4()}",
        f"/api/tables/{table_id}/branches",
    ):
        response = client.get(path, headers=_as(world.rep))
        assert response.status_code == 404, (path, response.text)
    deleted = client.delete(f"/api/tables/{table_id}", headers=_as(world.rep))
    assert deleted.status_code == 404, deleted.text


def test_a_grant_without_project_read_opens_nothing(client: TestClient, world: World) -> None:
    for path in _reads(world):
        response = client.get(path, headers=_as(world.no_read))
        assert response.status_code == 404, (path, response.text)
    listed = client.get("/api/projects", headers=_as(world.no_read))
    assert str(world.project.id) not in {row["id"] for row in listed.json()}
    # Listing and opening apply one rule, so no other list can surface it either.
    assert world.project.id not in visible_project_ids(world.session, world.no_read.id)
    assert world.project.id in visible_project_ids(world.session, world.rep.id)


def test_the_builtin_roles_keep_their_access(client: TestClient, world: World) -> None:
    type_id = _operation_type(client, world)
    for key, user in world.builtin.items():
        for path in _reads(world):
            response = client.get(path, headers=_as(user))
            assert response.status_code == 200, (key, path, response.text)
        tables = client.get(f"/api/tables?project_id={world.project.id}", headers=_as(user))
        assert tables.status_code == 200, (key, tables.text)

    proposals = {
        key: client.post(
            "/api/ontology/operation-runs",
            json={
                "operation_type_id": type_id,
                "target_entity_id": str(world.entity.id),
                "parameters": {"note": key},
            },
            headers=_as(user),
        ).status_code
        for key, user in world.builtin.items()
    }
    # A viewer cannot propose; the editor's run stays open, so the admin's
    # proposal for the same target is refused as a duplicate, not for authority.
    assert proposals == {"viewer": 404, "editor": 201, "admin": 409}, proposals
