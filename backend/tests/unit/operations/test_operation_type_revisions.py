"""Operation type revisions: what policy each run was proposed and executed under."""

from __future__ import annotations

import hashlib
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session, col, select

from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.models.automation import Function
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    EntityTypeDefinition,
)
from backend.models.knowledge.ontology_operation_type_revisions import (
    OntologyOperationTypeRevision,
)
from backend.models.knowledge.ontology_operations import (
    OntologyOperationRun,
)
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.ontology.operations import (
    create_operation_run,
    create_operation_type,
    execute_operation_run,
    update_operation_type,
)
from backend.modules.ontology.operations.type_revisions import (
    POLICY_FIELDS,
    definition_sha256,
    operation_type_definition,
)
from backend.tests.conftest import DEFAULT_TEST_TENANT_ID

pytestmark = pytest.mark.unit

_AUTO_EXECUTE = {"requires_approval": False, "allow_auto_execute": True}
_ADMIN = BUILTIN_ROLE_CAPABILITIES["admin"]


def _seed_target(session: Session, project: Project) -> Entity:
    session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="permit",
            display_name="Permit",
            stratum=STRATUM_OPERATIONAL,
            operational_config={
                "enabled": True,
                "initial_state": "submitted",
                "states": [
                    {"name": "submitted", "display_name": "Submitted"},
                    {"name": "reviewed", "display_name": "Reviewed"},
                ],
            },
        )
    )
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="permit",
        canonical_name="Permit 42",
    )
    session.add(entity)
    session.flush()
    return entity


def _create_type(session: Session, project: Project, actor_id: uuid.UUID, **overrides):
    values = {
        "name": "review_permit",
        "display_name": "Review permit",
        "target_entity_type": "permit",
        "parameter_schema": {"type": "object", "properties": {}},
        "approval_policy": _AUTO_EXECUTE,
        "execution_adapter": "noop",
        **overrides,
    }
    return create_operation_type(session, project=project, actor_id=actor_id, **values)


def _update(session: Session, project: Project, operation_type, actor_id=None, **changes):
    """``update_operation_type`` as the PATCH route calls it: every field passed."""

    values = {
        "display_name": operation_type.display_name,
        "description": operation_type.description,
        "target_entity_type": operation_type.target_entity_type,
        "parameter_schema": operation_type.parameter_schema,
        "allowed_source_states": operation_type.allowed_source_states,
        "resulting_state": operation_type.resulting_state,
        "approval_policy": operation_type.approval_policy,
        "side_effect_kind": operation_type.side_effect_kind,
        "execution_adapter": operation_type.execution_adapter,
        "adapter_config": operation_type.adapter_config,
        "effect_schema": operation_type.effect_schema,
        **changes,
    }
    return update_operation_type(
        session, operation_type=operation_type, project=project, actor_id=actor_id, **values
    )


def _revisions(
    session: Session, operation_type_id: uuid.UUID
) -> list[OntologyOperationTypeRevision]:
    return list(
        session.exec(
            select(OntologyOperationTypeRevision)
            .where(OntologyOperationTypeRevision.operation_type_id == operation_type_id)
            .order_by(col(OntologyOperationTypeRevision.revision))
        ).all()
    )


def _stored_sha256(session: Session, revision_id: uuid.UUID) -> str:
    """The digest recomputed from the stored column alone."""

    return session.execute(
        text(
            "SELECT encode(sha256(convert_to(definition::text, 'UTF8')), 'hex') "
            "FROM ontology_operation_type_revisions WHERE id = :id"
        ),
        {"id": revision_id},
    ).scalar_one()


def test_create_records_revision_one_with_the_policy_definition(
    db_session: Session, project: Project, admin_user
) -> None:
    _seed_target(db_session, project)
    operation_type = _create_type(db_session, project, admin_user.id)

    [revision] = _revisions(db_session, operation_type.id)
    assert revision.revision == 1
    assert revision.created_by == admin_user.id
    assert revision.project_id == project.id
    assert revision.tenant_id == project.tenant_id
    assert revision.project_branch_id is None
    assert set(revision.definition) == set(POLICY_FIELDS)
    assert revision.definition == operation_type_definition(operation_type)
    assert revision.definition["approval_policy"] == _AUTO_EXECUTE
    assert revision.definition["status"] == "active"
    assert revision.definition_sha256 == _stored_sha256(db_session, revision.id)


def test_a_policy_change_appends_the_next_revision(
    db_session: Session, project: Project, admin_user
) -> None:
    _seed_target(db_session, project)
    operation_type = _create_type(db_session, project, admin_user.id)
    gated = {"requires_approval": True, "allow_auto_execute": False}

    _update(db_session, project, operation_type, actor_id=None, approval_policy=gated)
    _update(
        db_session,
        project,
        operation_type,
        actor_id=None,
        allowed_source_states=["submitted"],
        resulting_state="reviewed",
    )

    first, second, third = _revisions(db_session, operation_type.id)
    assert [first.revision, second.revision, third.revision] == [1, 2, 3]
    assert first.definition["approval_policy"] == _AUTO_EXECUTE
    assert second.definition["approval_policy"] == gated
    assert second.definition["resulting_state"] is None
    assert third.definition["resulting_state"] == "reviewed"
    assert third.definition["allowed_source_states"] == ["submitted"]
    assert len({first.definition_sha256, second.definition_sha256, third.definition_sha256}) == 3
    for revision in (first, second, third):
        assert revision.definition_sha256 == _stored_sha256(db_session, revision.id)
    assert first.created_by == admin_user.id
    assert second.created_by is None and third.created_by is None


def test_no_op_and_label_only_updates_record_nothing(
    db_session: Session, project: Project, admin_user
) -> None:
    _seed_target(db_session, project)
    operation_type = _create_type(db_session, project, admin_user.id)

    _update(db_session, project, operation_type, actor_id=admin_user.id)
    _update(
        db_session,
        project,
        operation_type,
        actor_id=admin_user.id,
        display_name="Review the permit",
        description="Labels are not policy.",
    )

    assert [revision.revision for revision in _revisions(db_session, operation_type.id)] == [1]


def test_revisions_refuse_content_edits_but_follow_ownership_relabels(
    db_session: Session, project: Project, admin_user
) -> None:
    _seed_target(db_session, project)
    operation_type = _create_type(db_session, project, admin_user.id)
    [revision] = _revisions(db_session, operation_type.id)
    branch = ProjectBranch(tenant_id=project.tenant_id, project_id=project.id, name="Relabel")
    db_session.add(branch)
    db_session.flush()

    for assignment in (
        'definition = \'{"name": "rewritten"}\'::jsonb',
        "definition_sha256 = repeat('0', 64)",
        "revision = 7",
        "created_by = NULL",
    ):
        with pytest.raises(DBAPIError, match="immutable"), db_session.begin_nested():
            db_session.execute(
                text(f"UPDATE ontology_operation_type_revisions SET {assignment} WHERE id = :id"),
                {"id": revision.id},
            )

    other_tenant = uuid.uuid4()
    db_session.execute(
        text(
            "UPDATE ontology_operation_type_revisions "
            "SET tenant_id = :tenant, project_branch_id = :branch WHERE id = :id"
        ),
        {"tenant": other_tenant, "branch": branch.id, "id": revision.id},
    )
    relabelled = db_session.execute(
        text(
            "SELECT tenant_id, project_branch_id, revision, definition_sha256 "
            "FROM ontology_operation_type_revisions WHERE id = :id"
        ),
        {"id": revision.id},
    ).one()
    assert (relabelled.tenant_id, relabelled.project_branch_id) == (other_tenant, branch.id)
    assert (relabelled.revision, relabelled.definition_sha256) == (1, revision.definition_sha256)


def test_run_records_the_revision_it_was_proposed_and_executed_under(
    db_session: Session, project: Project, admin_user
) -> None:
    target = _seed_target(db_session, project)
    operation_type = _create_type(db_session, project, admin_user.id)
    run = create_operation_run(
        db_session,
        operation_type=operation_type,
        target_entity=target,
        actor_id=admin_user.id,
        caller_capabilities=_ADMIN,
    )
    proposed = run.operation_type_revision_id
    assert proposed == _revisions(db_session, operation_type.id)[0].id
    assert run.executed_operation_type_revision_id is None

    # Edited after the proposal and before execution.
    _update(
        db_session,
        project,
        operation_type,
        actor_id=admin_user.id,
        parameter_schema={"type": "object", "properties": {"note": {"type": "string"}}},
    )
    execute_operation_run(db_session, run=run, actor_id=admin_user.id, caller_capabilities=_ADMIN)
    db_session.flush()

    first, second = _revisions(db_session, operation_type.id)
    assert run.status == "succeeded"
    assert run.operation_type_revision_id == first.id
    assert run.executed_operation_type_revision_id == second.id
    assert run.function_source_sha256 is None


def test_a_definition_changed_outside_the_application_is_recorded_before_a_run(
    db_session: Session, project: Project, admin_user
) -> None:
    target = _seed_target(db_session, project)
    operation_type = _create_type(db_session, project, admin_user.id)
    db_session.execute(
        text(
            "UPDATE ontology_operation_type_definitions "
            "SET side_effect_kind = 'external' WHERE id = :id"
        ),
        {"id": operation_type.id},
    )
    db_session.refresh(operation_type)

    run = create_operation_run(
        db_session,
        operation_type=operation_type,
        target_entity=target,
        actor_id=admin_user.id,
        caller_capabilities=_ADMIN,
    )

    first, second = _revisions(db_session, operation_type.id)
    assert second.definition["side_effect_kind"] == "external"
    assert second.created_by is None
    assert run.operation_type_revision_id == second.id


def _function_type(session: Session, project: Project, actor_id: uuid.UUID):
    function = Function(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Score permit",
        source_code='def main(context):\n    return {"outputs": []}\n',
    )
    session.add(function)
    session.flush()
    operation_type = _create_type(
        session,
        project,
        actor_id,
        name="score_permit",
        execution_adapter="function",
        adapter_config={"function_id": str(function.id)},
    )
    return function, operation_type


def test_function_run_records_the_digest_of_the_source_it_executed(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    target = _seed_target(db_session, project)
    function, operation_type = _function_type(db_session, project, admin_user.id)
    run = create_operation_run(
        db_session,
        operation_type=operation_type,
        target_entity=target,
        actor_id=admin_user.id,
        caller_capabilities=_ADMIN,
    )
    # Edited in place after the proposal: the run must record what it ran.
    function.source_code = 'def main(context):\n    return {"outputs": [], "v": 2}\n'
    db_session.add(function)
    db_session.flush()
    executed_sources: list[str] = []

    def sandbox(_session, *, source_code, **_kwargs):
        executed_sources.append(source_code)
        return {"outputs": []}

    monkeypatch.setattr(
        "backend.modules.managed_pipelines.function_runtime.preview_function_source", sandbox
    )
    execute_operation_run(db_session, run=run, actor_id=admin_user.id, caller_capabilities=_ADMIN)
    db_session.flush()

    assert run.status == "succeeded"
    assert executed_sources == [function.source_code]
    assert (
        run.function_source_sha256
        == hashlib.sha256(executed_sources[0].encode("utf-8")).hexdigest()
    )


def test_a_failed_function_run_keeps_the_digest_of_the_source_that_failed(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    target = _seed_target(db_session, project)
    function, operation_type = _function_type(db_session, project, admin_user.id)
    run = create_operation_run(
        db_session,
        operation_type=operation_type,
        target_entity=target,
        actor_id=admin_user.id,
        caller_capabilities=_ADMIN,
    )

    def sandbox(_session, **_kwargs):
        raise RuntimeError("function raised")

    monkeypatch.setattr(
        "backend.modules.managed_pipelines.function_runtime.preview_function_source", sandbox
    )
    with pytest.raises(RuntimeError, match="function raised"):
        execute_operation_run(
            db_session, run=run, actor_id=admin_user.id, caller_capabilities=_ADMIN
        )
    db_session.flush()
    stored = db_session.get(OntologyOperationRun, run.id)

    assert stored is not None and stored.status == "failed"
    assert (
        stored.function_source_sha256
        == hashlib.sha256(function.source_code.encode("utf-8")).hexdigest()
    )
    assert (
        stored.executed_operation_type_revision_id
        == _revisions(db_session, operation_type.id)[0].id
    )


def test_definition_digest_ignores_key_order_and_number_spelling(db_session: Session) -> None:
    assert definition_sha256(db_session, {"b": 1.0, "a": [1, 2]}) == definition_sha256(
        db_session, {"a": [1, 2], "b": 1.00}
    )


def test_project_deletion_cascades_through_runs_and_revisions(
    db_session: Session, admin_user
) -> None:
    project = Project(
        tenant_id=DEFAULT_TEST_TENANT_ID,
        name="Doomed project",
        owner_id=admin_user.id,
    )
    db_session.add(project)
    db_session.flush()
    target = _seed_target(db_session, project)
    operation_type = _create_type(db_session, project, admin_user.id)
    run = create_operation_run(
        db_session,
        operation_type=operation_type,
        target_entity=target,
        actor_id=admin_user.id,
        caller_capabilities=_ADMIN,
    )
    _update(db_session, project, operation_type, side_effect_kind="external")
    execute_operation_run(db_session, run=run, actor_id=admin_user.id, caller_capabilities=_ADMIN)
    db_session.flush()
    operation_type_id = operation_type.id

    db_session.execute(text("DELETE FROM projects WHERE id = :id"), {"id": project.id})

    assert not db_session.execute(
        text("SELECT 1 FROM ontology_operation_type_revisions WHERE operation_type_id = :id"),
        {"id": operation_type_id},
    ).first()
    assert not db_session.execute(
        text("SELECT 1 FROM ontology_operation_type_definitions WHERE id = :id"),
        {"id": operation_type_id},
    ).first()
