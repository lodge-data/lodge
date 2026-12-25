"""Operation runs enforce canonical record access, not legacy per-route gates.

Each test classifies records through canonical access tuples and operation
contributions, then reads or acts as a real principal on the runtime role, so
row-level security and ``lodge_denied_access_operations`` decide.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from sqlmodel import Session

from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.projects.projects import Project
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.operations import create_operation_run
from backend.modules.ontology.operations.errors import (
    OperationPolicyError,
    OperationValidationError,
)
from backend.modules.ontology.operations.external_task_world_inputs import (
    enforce_world_snapshot_policy,
)
from backend.modules.ontology.operations.function_graph_snapshot import graph_snapshot_input
from backend.modules.ontology.operations.run_edits import update_operation_run_target_properties
from backend.modules.ontology.operations.run_queries import (
    count_pending_operation_runs,
    list_operation_runs,
)
from backend.modules.ontology.operations.runtime_counts import runtime_type_counts
from backend.modules.permissions.data_access.property_values import set_rule_properties
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.support.guest_access import (
    AthleteKeys,
    define_dimension,
    grant_principal,
    owner_role,
    restrict_entity,
    restrict_operation,
)
from backend.tests.unit.tabular.test_operation_editable_surface import _draft_type, _send_op
from backend.tests.unit.network.test_operation_function_graph_projection import _seed_projected_graph

pytestmark = pytest.mark.integration


@pytest.fixture
def member(db_session: Session, project: Project) -> User:
    """An ordinary editor of the project, in its tenant, with no access keys."""
    from backend.models.projects.members import ProjectMember
    from backend.modules.permissions.role_lookup import role_id_for_key

    user = User(
        tenant_id=project.tenant_id,
        email=f"member-{uuid.uuid4().hex}@test.local",
        display_name="Member",
        is_active=True,
    )
    db_session.add(user)
    db_session.flush()
    db_session.add(
        ProjectMember(
            project_id=project.id,
            user_id=user.id,
            role_id=role_id_for_key(db_session, key="editor", tenant_id=None),
        )
    )
    db_session.flush()
    return user


@contextmanager
def _as(project: Project, user: User) -> Iterator[AccessPrincipal]:
    principal = AccessPrincipal("user", str(user.id))
    with tenant_scope(project.tenant_id), principal_scope(principal):
        yield principal


def _draft(session: Session, project: Project, name: str) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="email_draft",
        canonical_name=name,
        properties={
            "subject": f"Subject {name}",
            "body": "Body",
            "recipient_email": "person@example.com",
            "provider_message_id": "msg",
        },
    )
    session.add(entity)
    session.flush()
    return entity


def _protect_property(
    session: Session, defined: AthleteKeys, entity: Entity, name: str, *values: str
) -> None:
    """A canonical property rule: the value moves to the policed protected store."""
    requirement = AccessRequirements(
        frozenset({ScopeRequirement(defined.dimension, frozenset(defined.keys[v] for v in values))})
    )
    with owner_role(session):
        set_rule_properties(
            session,
            defined.project_id,
            AssetKind.ENTITY,
            entity.id,
            uuid.uuid4(),
            {name: requirement},
        )
    session.expire_all()


def _runs_world(session: Session, project: Project, owner: User):
    _draft_type(session, project)
    operation_type = _send_op(session, project, owner)
    open_draft = _draft(session, project, "Open")
    staff_draft = _draft(session, project, "Staff only")
    write_only = _draft(session, project, "Write restricted")
    runs = {
        name: create_operation_run(
            session,
            operation_type=operation_type,
            target_entity=draft,
            actor_id=owner.id,
            caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
        )
        for name, draft in (
            ("open", open_draft),
            ("staff", staff_draft),
            ("write_only", write_only),
        )
    }
    session.flush()
    defined = define_dimension(session, project, "team", ["staff", "editors"])
    restrict_entity(session, defined, staff_draft.id, "staff")
    restrict_operation(session, defined, "entity", write_only.id, "write", "editors")
    return operation_type, runs, defined


def test_run_queue_lists_only_runs_about_readable_targets(
    db_session: Session, project: Project, admin_user: User, member: User
) -> None:
    _, runs, defined = _runs_world(db_session, project, admin_user)

    with _as(project, member):
        listed = {
            row.id
            for row in list_operation_runs(
                db_session, project_id=project.id, tenant_id=project.tenant_id
            )
        }
        pending = count_pending_operation_runs(
            db_session, project_id=project.id, tenant_id=project.tenant_id
        )
    assert listed == {runs["open"].id, runs["write_only"].id}
    assert pending == 2

    with _as(project, member) as principal:
        grant_principal(db_session, defined, principal, "staff")
        listed = {
            row.id
            for row in list_operation_runs(
                db_session, project_id=project.id, tenant_id=project.tenant_id
            )
        }
    assert listed == {run.id for run in runs.values()}


def test_target_edits_require_the_callers_own_write_access(
    db_session: Session, project: Project, admin_user: User, member: User
) -> None:
    _, runs, defined = _runs_world(db_session, project, admin_user)
    run = runs["write_only"]
    with _as(project, member):
        with pytest.raises(OperationPolicyError) as refused:
            update_operation_run_target_properties(
                db_session,
                run=run,
                properties={"subject": "Changed"},
                actor_id=member.id,
                caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
            )
    assert "Changed" not in str(refused.value)

    with _as(project, member) as principal:
        grant_principal(db_session, defined, principal, "editors")
        update_operation_run_target_properties(
            db_session,
            run=run,
            properties={"subject": "Changed"},
            actor_id=member.id,
            caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
        )
        target = db_session.get(Entity, run.target_entity_id)
        assert target is not None
        db_session.refresh(target)
        assert target.properties["subject"] == "Changed"


def test_runtime_counts_aggregate_only_admitted_records(
    db_session: Session, project: Project, admin_user: User, member: User
) -> None:
    db_session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="route",
            display_name="Route",
            stratum="operational",
            operational_config={"enabled": True, "initial_state": "active", "states": []},
        )
    )
    routes = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="route",
            canonical_name=f"Route {index}",
        )
        for index in range(3)
    ]
    db_session.add_all(routes)
    db_session.flush()
    defined = define_dimension(db_session, project, "team", ["staff", "analysts"])
    restrict_entity(db_session, defined, routes[0].id, "staff")
    restrict_operation(db_session, defined, "entity", routes[1].id, "aggregate", "analysts")

    with _as(project, member):
        counts = runtime_type_counts(db_session, project=project, entity_types=["route"])
        # The aggregate-only restriction never hides the record from a read.
        assert db_session.get(Entity, routes[1].id) is not None
    assert counts["route"]["loaded"] == 1

    with _as(project, member) as principal:
        grant_principal(db_session, defined, principal, "staff", "analysts")
        counts = runtime_type_counts(db_session, project=project, entity_types=["route"])
    assert counts["route"]["loaded"] == 3


def _function_run(session: Session, project: Project, owner: User):
    study, parameter, _, function = _seed_projected_graph(session, project)
    run = SimpleNamespace(
        id=uuid.uuid4(),
        project_id=project.id,
        tenant_id=project.tenant_id,
        executed_by=owner.id,
        approved_by=None,
        proposed_by=owner.id,
        origin_api_key_ids=[],
    )
    return study, parameter, run


def test_function_graph_input_refuses_records_with_unreadable_values(
    db_session: Session, project: Project, member: User
) -> None:
    study, parameter, run = _function_run(db_session, project, member)
    defined = define_dimension(db_session, project, "team", ["engineering"])
    _protect_property(db_session, defined, parameter, "value", "engineering")
    config = {"max_hops": 2}

    with _as(project, member):
        with pytest.raises(OperationValidationError, match="read scope"):
            graph_snapshot_input(db_session, run=run, target=study, config=config)

    with _as(project, member) as principal:
        grant_principal(db_session, defined, principal, "engineering")
        snapshot, _, _ = graph_snapshot_input(db_session, run=run, target=study, config=config)
    row = next(item for item in snapshot["entities"] if item["id"] == str(parameter.id))
    assert row["properties"]["value"] == 0.1625


def test_function_graph_input_never_contains_an_unreadable_dependency(
    db_session: Session, project: Project, member: User
) -> None:
    """A declared hidden dependency fails rather than silently changing the input."""
    study, parameter, run = _function_run(db_session, project, member)
    defined = define_dimension(db_session, project, "team", ["engineering"])
    study_id, parameter_id = str(study.id), str(parameter.id)
    restrict_entity(db_session, defined, parameter.id, "engineering")
    db_session.expunge(parameter)

    with _as(project, member):
        with pytest.raises(OperationValidationError, match="records you can't read"):
            graph_snapshot_input(db_session, run=run, target=study, config={"max_hops": 2})

    with _as(project, member) as principal:
        grant_principal(db_session, defined, principal, "engineering")
        snapshot, _, _ = graph_snapshot_input(
            db_session, run=run, target=study, config={"max_hops": 2}
        )
    assert {item["id"] for item in snapshot["entities"]} == {study_id, parameter_id}


def test_world_snapshot_disclosure_requires_every_record_readable(
    db_session: Session, project: Project, admin_user: User, member: User
) -> None:
    visible = _plain_entity(db_session, project, "Dock")
    restricted = _plain_entity(db_session, project, "Vault")
    defined = define_dimension(db_session, project, "site", ["secure"])
    restrict_entity(db_session, defined, restricted.id, "secure")
    run = SimpleNamespace(
        id=uuid.uuid4(),
        project_id=project.id,
        tenant_id=project.tenant_id,
        approved_by=member.id,
        executed_by=member.id,
        proposed_by=member.id,
    )
    snapshot = SimpleNamespace(
        id=uuid.uuid4(),
        content_hash="hash",
        snapshot={
            "entities": [{"id": str(visible.id)}, {"id": str(restricted.id)}],
            "relationships": [],
        },
    )

    with _as(project, member):
        with pytest.raises(OperationValidationError, match="restricted ontology data"):
            enforce_world_snapshot_policy(db_session, run=run, snapshot=snapshot)

    with _as(project, member) as principal:
        grant_principal(db_session, defined, principal, "secure")
        enforce_world_snapshot_policy(db_session, run=run, snapshot=snapshot)


def _plain_entity(session: Session, project: Project, name: str) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="site_object",
        canonical_name=name,
    )
    session.add(entity)
    session.flush()
    return entity
