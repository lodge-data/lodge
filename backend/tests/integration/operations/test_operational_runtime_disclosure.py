"""Shared operational projections retain read, aggregate and public release rules."""

from __future__ import annotations

import uuid
from contextlib import nullcontext
from datetime import timedelta
from types import SimpleNamespace

import pytest
from sqlmodel import select

from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.ontology_operations import OntologyObjectState
from backend.models.projects.projects import Project
from backend.modules.ontology.operations import create_operation_run, create_operation_type
from backend.modules.ontology.operations.runtime_view import build_operations_runtime
from backend.modules.permissions import add_member
from backend.modules.permissions.data_access.store import replace_principal_grants
from backend.modules.permissions.disclosure import public_disclosure
from backend.tests.integration.access.test_operation_runs_access import _as
from backend.tests.integration.access.test_operation_runs_access import member as member
from backend.tests.support.guest_access import (
    define_dimension,
    grant_principal,
    owner_role,
    restrict_operation,
)
from backend.tests.support.protected_values import protect_property

pytestmark = pytest.mark.integration
SECRET = "a private operational value"


@pytest.fixture
def runtime_case(db_session, project, admin_user):
    definition = EntityTypeDefinition(
        project_id=project.id,
        tenant_id=project.tenant_id,
        name="review_record",
        display_name="Review record",
        stratum="operational",
        operational_config={
            "enabled": True,
            "initial_state": "queued",
            "states": [{"name": "queued", "display_name": "Queued"}],
        },
    )
    target = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type=definition.name,
        canonical_name="First review",
        properties={"subject": SECRET},
    )
    other = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type=definition.name,
        canonical_name="Second review",
        properties={"subject": "Open value"},
    )
    db_session.add_all([definition, target, other])
    db_session.flush()
    types = [
        create_operation_type(
            db_session,
            project=project,
            name=f"review_{index}",
            display_name=f"Review {index}",
            target_entity_type=definition.name,
            execution_adapter="noop",
            approval_policy={"requires_approval": True},
            actor_id=admin_user.id,
        )
        for index in range(2)
    ]
    runs = [
        create_operation_run(
            db_session,
            operation_type=operation_type,
            target_entity=entity,
            actor_id=admin_user.id,
            caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
        )
        for operation_type, entity in ((types[0], target), (types[1], target), (types[0], other))
    ]
    latest = runs[1]
    latest.error = f"validation failed for {SECRET!r}"
    latest.updated_at = utcnow() + timedelta(seconds=1)
    state = db_session.exec(
        select(OntologyObjectState).where(OntologyObjectState.entity_id == target.id)
    ).one()
    state.state_context = {"validation_input": SECRET}
    db_session.add_all([latest, state])
    db_session.flush()
    keys = define_dimension(db_session, project, "runtime-clearance", ["staff"])
    return SimpleNamespace(
        target=target,
        target_id=target.id,
        other=other,
        other_id=other.id,
        latest=latest,
        latest_id=latest.id,
        older=runs[0],
        older_id=runs[0].id,
        other_run=runs[2],
        types=types,
        definition=definition,
        keys=keys,
    )


def _runtime(session, project, actor, *, public=False, **kwargs):
    definitions = session.exec(
        select(EntityTypeDefinition).where(EntityTypeDefinition.project_id == project.id)
    ).all()
    with _as(project, actor), public_disclosure() if public else nullcontext():
        return build_operations_runtime(
            session,
            project=project,
            entity_types=list(definitions),
            prioritize_pending=kwargs.pop("prioritize_pending", False),
            **kwargs,
        )


def _target(read, case):
    return next(row for row in read.objects if row.id == case.target_id)


def test_runtime_masks_error_quoting_a_read_protected_target(
    db_session,
    project,
    member,
    runtime_case,
):
    case = runtime_case
    protect_property(db_session, case.keys, case.target_id, "subject", "staff")
    read = _runtime(db_session, project, member)
    target = _target(read, case)
    assert target.state is None and target.state_visibility == "withheld"
    assert target.state_context == {} and "subject" not in target.properties
    assert SECRET not in read.model_dump_json()
    assert target.latest_operation is not None and target.latest_operation.error is not None
    with _as(project, member) as principal:
        grant_principal(db_session, case.keys, principal, "staff")
    shown = _target(_runtime(db_session, project, member), case)
    assert shown.properties["subject"] == SECRET
    assert SECRET in shown.latest_operation.error


def test_runtime_hides_state_context_and_error_for_embed_only_fields(
    db_session,
    project,
    member,
    runtime_case,
):
    case = runtime_case
    restrict_operation(
        db_session,
        case.keys,
        "entity",
        case.target_id,
        "embed",
        "staff",
        property_name="subject",
    )
    private = _target(_runtime(db_session, project, member), case)
    assert private.state == "queued" and private.state_context["validation_input"] == SECRET
    assert private.properties["subject"] == SECRET
    public = _target(_runtime(db_session, project, member, public=True), case)
    assert public.state is None and public.state_visibility == "withheld"
    assert public.state_context == {} and "subject" not in public.properties
    assert SECRET not in public.model_dump_json()
    with _as(project, member) as principal:
        grant_principal(db_session, case.keys, principal, "staff")
    shown = _target(_runtime(db_session, project, member, public=True), case)
    assert shown.state == "queued" and shown.state_visibility == "accessible"
    assert shown.state_context["validation_input"] == SECRET
    assert shown.properties["subject"] == SECRET


def test_runtime_selects_and_counts_only_publicly_admitted_runs(
    db_session,
    project,
    member,
    runtime_case,
):
    case = runtime_case
    restrict_operation(
        db_session, case.keys, "ontology_operation", case.latest_id, "embed", "staff"
    )
    private = _runtime(db_session, project, member)
    assert _target(private, case).open_operation_count == 2
    assert private.object_types[0].open_operation_count == 3
    public = _runtime(db_session, project, member, public=True)
    target = _target(public, case)
    assert target.open_operation_count == target.pending_approval_count == 1
    assert target.latest_operation.id == case.older_id
    assert public.object_types[0].open_operation_count == 2
    with _as(project, member) as principal:
        grant_principal(db_session, case.keys, principal, "staff")
    shown = _runtime(db_session, project, member, public=True)
    assert _target(shown, case).open_operation_count == 2
    assert _target(shown, case).latest_operation.id == case.latest_id
    assert shown.object_types[0].open_operation_count == 3


def test_runtime_counts_honor_run_aggregate_requirements(
    db_session,
    project,
    member,
    runtime_case,
):
    case = runtime_case
    restrict_operation(
        db_session, case.keys, "ontology_operation", case.latest_id, "aggregate", "staff"
    )
    read = _runtime(db_session, project, member)
    assert _target(read, case).latest_operation.id == case.latest_id
    assert _target(read, case).open_operation_count == 1
    assert read.object_types[0].open_operation_count == 2


def test_runtime_masks_unreadable_model_result_errors(db_session, project, member, runtime_case):
    case = runtime_case
    case.latest.result = {"adapter": "model_inference"}
    db_session.add(case.latest)
    db_session.flush()
    read = _target(_runtime(db_session, project, member), case)
    assert read.state == "queued" and read.properties["subject"] == SECRET
    assert read.latest_operation.error is not None
    assert SECRET not in read.latest_operation.error


def test_runtime_priority_ignores_hidden_runs_before_limit(
    db_session,
    project,
    member,
    runtime_case,
):
    case = runtime_case
    case.other.updated_at = utcnow() + timedelta(seconds=2)
    db_session.add(case.other)
    for run_id in (case.older_id, case.latest_id):
        restrict_operation(db_session, case.keys, "ontology_operation", run_id, "embed", "staff")
    read = _runtime(
        db_session,
        project,
        member,
        public=True,
        prioritize_pending=True,
        limit=1,
    )
    assert [row.id for row in read.objects] == [case.other_id]
    assert read.objects[0].open_operation_count == 1
    assert read.object_types[0].open_operation_count == 1


def test_runtime_does_not_publish_operation_type_metadata_from_another_project(
    db_session,
    project,
    admin_user,
    member,
    runtime_case,
):
    case = runtime_case
    other_project = Project(
        name="Other runtime project", owner_id=admin_user.id, tenant_id=project.tenant_id
    )
    db_session.add(other_project)
    db_session.flush()
    add_member(db_session, project_id=other_project.id, user_id=member.id, role="editor")
    db_session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=other_project.id,
            name="review_record",
            display_name="Review record",
            stratum="operational",
            operational_config=case.definition.operational_config,
        )
    )
    db_session.flush()
    foreign = create_operation_type(
        db_session,
        project=other_project,
        name="other_project_action",
        display_name="Other project action",
        target_entity_type="review_record",
        execution_adapter="noop",
        actor_id=admin_user.id,
    )
    # Retained inconsistent foreign keys cannot lend another project's metadata.
    with owner_role(db_session):
        case.latest.operation_type_id = foreign.id
        db_session.add(case.latest)
        db_session.flush()
    read = _target(_runtime(db_session, project, member), case)
    assert read.latest_operation.operation_name is None
    assert read.latest_operation.operation_display_name is None
    assert "Other project action" not in read.model_dump_json()


def test_runtime_rechecks_embed_clearance_after_revocation(
    db_session,
    project,
    member,
    runtime_case,
):
    case = runtime_case
    restrict_operation(
        db_session, case.keys, "entity", case.target_id, "embed", "staff", property_name="subject"
    )
    source = uuid.uuid4()
    with _as(project, member) as principal:
        with owner_role(db_session):
            replace_principal_grants(
                db_session,
                project.id,
                principal,
                source_kind="direct",
                source_id=source,
                key_ids=[case.keys.keys["staff"]],
            )
    shown = _target(_runtime(db_session, project, member, public=True), case)
    assert shown.state_context["validation_input"] == SECRET
    with _as(project, member) as principal:
        with owner_role(db_session):
            replace_principal_grants(
                db_session, project.id, principal, source_kind="direct", source_id=source
            )
    hidden = _target(_runtime(db_session, project, member, public=True), case)
    assert hidden.state is None and hidden.state_context == {}
    assert SECRET not in hidden.model_dump_json()


def test_runtime_keeps_a_genuinely_absent_readable_state_virtual(
    db_session,
    project,
    member,
    runtime_case,
):
    entity = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="review_record",
        canonical_name="No operation yet",
    )
    db_session.add(entity)
    db_session.flush()
    entity_id = entity.id
    read = _runtime(db_session, project, member, public=True)
    item = next(row for row in read.objects if row.id == entity_id)
    assert item.state == "queued" and item.state_visibility == "accessible"
    assert item.state_context == {} and item.latest_operation is None
    assert item.open_operation_count == item.pending_approval_count == 0
    assert (
        db_session.exec(
            select(OntologyObjectState).where(OntologyObjectState.entity_id == entity_id)
        ).first()
        is None
    )
