"""Operational records reach the agent through the same gates as world records.

``query_ontology`` used to read with the world-view filter, which hid every
operational record from the agent. Lifting that filter must not open a side
door: record read restrictions, read-restricted properties and fields withheld
from the ``agent`` operation have to apply to an operational record exactly as
they do to a world record. Each case below runs once per stratum and asserts
the same outcome.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from typing import Any

import pytest
from sqlmodel import Session

from backend.core.agent.ontology_query_tool import QueryOntologyTool
from backend.core.auth.base import AuthUser
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.role_definitions import RoleDefinition
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    STRATUM_WORLD,
    EntityTypeDefinition,
)
from backend.models.knowledge.ontology_property_definitions import OntologyPropertyDefinition
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.property_values.service import (
    sync_property_values_for_entity_ids,
)
from backend.modules.permissions.data_access.property_values import set_rule_properties
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.support.guest_access import (
    define_dimension,
    grant_principal,
    owner_role,
    restrict_entity,
    restrict_operation,
)

pytestmark = pytest.mark.unit

_TYPES = {"account": STRATUM_WORLD, "work_order": STRATUM_OPERATIONAL}
_CAPABILITIES = [
    "project.read",
    "ontology.schema.read",
    "ontology.data.read",
    "operation.type.read",
    "operation.run.read",
    "agent.use",
    "agent.tool.read",
]
_ADDRESS = "12 Elm St"
_SSN = "123-45-6789"


@pytest.fixture
def scenario(db_session: Session, provisioned_tenant, admin_user: User) -> dict[str, Any]:
    tenant_id = provisioned_tenant.id

    def user(name: str) -> User:
        row = User(
            tenant_id=tenant_id,
            email=f"{name}-{uuid.uuid4().hex[:8]}@example.test",
            display_name=name,
            hashed_password="x",
            is_active=True,
        )
        db_session.add(row)
        db_session.flush()
        return row

    owner = user("owner")
    rep = user("rep")
    project = Project(tenant_id=tenant_id, name="Mixed strata", owner_id=owner.id)
    db_session.add(project)
    db_session.flush()
    db_session.add(
        OntologyPropertyDefinition(
            tenant_id=tenant_id, project_id=project.id, name="rep_id", value_type="string"
        )
    )
    for name, stratum in _TYPES.items():
        db_session.add(
            EntityTypeDefinition(
                tenant_id=tenant_id,
                project_id=project.id,
                name=name,
                display_name=name.replace("_", " ").title(),
                stratum=stratum,
            )
        )
    role = RoleDefinition(
        tenant_id=tenant_id,
        project_id=project.id,
        scope="project",
        key=f"rep-{uuid.uuid4().hex[:6]}",
        name="Rep",
        capabilities=_CAPABILITIES,
        public_label="member",
        grants_project_read=True,
        created_by=admin_user.id,
    )
    db_session.add(role)
    db_session.flush()
    db_session.add(
        ProjectMember(
            tenant_id=tenant_id,
            project_id=project.id,
            user_id=rep.id,
            role_id=role.id,
            added_by=admin_user.id,
        )
    )
    db_session.flush()
    reps = define_dimension(db_session, project, "rep", ["E-1", "E-2"])
    clearance = define_dimension(db_session, project, "clearance", ["pii", "audit"])
    grant_principal(db_session, reps, AccessPrincipal("user", str(rep.id)), "E-1")
    audit = AccessRequirements(
        frozenset({ScopeRequirement(clearance.dimension, frozenset({clearance.keys["audit"]}))})
    )

    entity_ids: list[uuid.UUID] = []
    for entity_type in _TYPES:
        for value in ("E-1", "E-2"):
            entity = Entity(
                tenant_id=tenant_id,
                project_id=project.id,
                entity_type=entity_type,
                canonical_name=f"{entity_type} {value}",
                properties={"rep_id": value, "address": _ADDRESS, "ssn": _SSN},
            )
            db_session.add(entity)
            db_session.flush()
            entity_ids.append(entity.id)
            restrict_entity(db_session, reps, entity.id, value)
            restrict_operation(
                db_session, clearance, "entity", entity.id, "agent", "pii", property_name="address"
            )
            with owner_role(db_session):
                set_rule_properties(
                    db_session,
                    project.id,
                    AssetKind.ENTITY,
                    entity.id,
                    uuid.uuid4(),
                    {"ssn": audit},
                )
    sync_property_values_for_entity_ids(
        db_session, tenant_id=tenant_id, project_id=project.id, entity_ids=entity_ids
    )
    db_session.commit()
    return {"project": project, "rep": rep}


def _query(session_factory, scenario: dict[str, Any], **tool_input: Any) -> dict[str, Any]:
    project: Project = scenario["project"]
    rep: User = scenario["rep"]
    tool = QueryOntologyTool(
        session_factory,
        project.id,
        user_id=rep.id,
        auth_user=AuthUser(
            user_id=str(rep.id),
            email=rep.email,
            display_name=rep.display_name,
            tenant_id=rep.tenant_id,
        ),
    )
    with tenant_scope(project.tenant_id), principal_scope(AccessPrincipal("user", str(rep.id))):
        return asyncio.run(tool.execute(tool_input))


@pytest.mark.parametrize("entity_type", sorted(_TYPES))
def test_operational_and_world_records_share_every_agent_gate(
    db_session: Session, session_factory, scenario: dict[str, Any], entity_type: str
) -> None:
    result = _query(session_factory, scenario, entity_type=entity_type)

    # Record read restriction: only the rep's own row, for either stratum.
    assert [row["name"] for row in result["entities"]] == [f"{entity_type} E-1"]
    # A field withheld from agents and a read-restricted field are both absent.
    assert result["entities"][0]["properties"] == {"rep_id": "E-1"}
    serialized = json.dumps(result, default=str)
    assert _ADDRESS not in serialized
    assert _SSN not in serialized


def test_out_of_scope_operational_records_are_not_named_or_counted(
    db_session: Session, session_factory, scenario: dict[str, Any]
) -> None:
    listing = _query(session_factory, scenario, name_query="E-2")
    assert listing["entities"] == []

    types = _query(session_factory, scenario, list_filterable_properties=True)["entity_types"]
    assert {row["entity_type"]: (row["count"], row["stratum"]) for row in types} == {
        "account": (1, "world"),
        "work_order": (1, "operational"),
    }
