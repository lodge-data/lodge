"""A scheduled run never borrows an owner's authority for behaviour they did not author.

Actorless runs act as the definition owner. A pipeline editor who lacks the keys
for a record must not be able to make the owner's authority read and deliver it,
either by naming the owner or by editing the owner's pipeline.
"""

import uuid
from datetime import datetime, timezone
from unittest.mock import Mock

import pytest

from backend.core.middleware.principal_context import AccessPrincipal
from backend.models.pipelines import (
    ManagedPipelineDefinition,
    ManagedPipelineDefinitionCreate,
    ManagedPipelineDefinitionUpdate,
    ManagedPipelineRun,
    ManagedPipelineTriggerSpec,
)
from backend.models.projects.members import ProjectMember
from backend.modules.managed_pipelines.actor_access import run_actor
from backend.modules.managed_pipelines.definitions.service import (
    create_pipeline_definition,
    update_pipeline_definition,
)
from backend.modules.managed_pipelines.errors import (
    ManagedPipelinePermissionError,
    ManagedPipelineValidationError,
)
from backend.modules.managed_pipelines.runtime import writeback
from backend.modules.permissions.data_access.store import replace_principal_grants
from backend.modules.permissions.role_lookup import role_id_for_key
from backend.tests.api.access.test_data_access_operation_writes import _target
from backend.tests.integration.access.test_pipeline_outbound_access import _pipeline
from backend.tests.support.guest_access import (
    define_dimension,
    owner_role,
    restrict_operation,
)

pytestmark = pytest.mark.integration

_SCHEDULE = ManagedPipelineTriggerSpec(
    trigger_key="nightly",
    trigger_type="interval",
    display_name="Nightly",
    config={"interval_minutes": 1440},
)


@pytest.fixture(autouse=True)
def _acting_person(project, db_session):
    from backend.core.middleware.principal_context import principal_scope
    from backend.core.middleware.tenant_context import tenant_scope

    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(project.owner_id))),
    ):
        yield


def _editor(session, project, user):
    """An active project editor in the owner's tenant, holding no data keys."""
    user.tenant_id = project.tenant_id
    session.add(user)
    session.add(
        ProjectMember(
            project_id=project.id,
            user_id=user.id,
            role_id=role_id_for_key(session, key="editor", tenant_id=None),
        )
    )
    session.commit()
    return user


def _export_restricted_delivery(session, project, monkeypatch):
    """A delivery of a record whose export only the project owner's key admits."""
    source = _target(session, project)
    current, node, nodes = _pipeline(session, project, source, "notification")
    defined = define_dimension(session, project, "outbound", ["approved"])
    restrict_operation(session, defined, "entity", source.id, "export", "approved")
    with owner_role(session):
        replace_principal_grants(
            session,
            project.id,
            AccessPrincipal("user", str(project.owner_id)),
            source_kind="direct",
            source_id=uuid.uuid4(),
            key_ids=[defined.keys["approved"]],
        )
    session.commit()
    monkeypatch.setattr(writeback, "send_email", Mock())

    def deliver_as(actor_id):
        return writeback.dispatch_writeback_node(
            session,
            project=project,
            definition_node=node,
            run_node=current,
            run_nodes=nodes,
            actor_id=actor_id,
            now=datetime.now(timezone.utc),
        )

    return current, deliver_as


def _scheduled_run(session, current):
    """The run as the scheduler records it: no initiating person."""
    run = session.get(ManagedPipelineRun, current.run_id)
    run.actor_id = None
    run.trigger_reason = "interval"
    session.add(run)
    session.commit()
    return run


def test_editing_the_owners_pipeline_moves_scheduled_authority_to_the_editor(
    db_session, project, normal_user, monkeypatch
):
    editor = _editor(db_session, project, normal_user)
    current, deliver_as = _export_restricted_delivery(db_session, project, monkeypatch)
    update_pipeline_definition(
        db_session,
        project=project,
        definition_id=current.definition_id,
        body=ManagedPipelineDefinitionUpdate(triggers=[_SCHEDULE]),
        actor_id=editor.id,
    )
    db_session.commit()
    definition = db_session.get(ManagedPipelineDefinition, current.definition_id)
    assert definition.owner_id == editor.id

    actor = run_actor(db_session, project, _scheduled_run(db_session, current))
    assert actor == editor.id
    with pytest.raises(ManagedPipelineValidationError, match="cannot export"):
        deliver_as(actor)


def test_editor_cannot_keep_or_name_the_owner_for_their_behaviour(
    db_session, project, normal_user, monkeypatch
):
    editor = _editor(db_session, project, normal_user)
    current, _deliver_as = _export_restricted_delivery(db_session, project, monkeypatch)
    with pytest.raises(ManagedPipelinePermissionError):
        update_pipeline_definition(
            db_session,
            project=project,
            definition_id=current.definition_id,
            body=ManagedPipelineDefinitionUpdate(triggers=[_SCHEDULE], owner_id=project.owner_id),
            actor_id=editor.id,
        )
    db_session.rollback()
    with pytest.raises(ManagedPipelinePermissionError):
        create_pipeline_definition(
            db_session,
            project=project,
            body=ManagedPipelineDefinitionCreate(
                project_id=project.id,
                name=f"Lent {uuid.uuid4()}",
                owner_id=project.owner_id,
                triggers=[_SCHEDULE],
            ),
            actor_id=editor.id,
        )
    db_session.rollback()
    definition = db_session.get(ManagedPipelineDefinition, current.definition_id)
    assert definition.owner_id == project.owner_id


def test_owners_own_schedule_still_runs_as_the_owner(db_session, project, monkeypatch):
    current, deliver_as = _export_restricted_delivery(db_session, project, monkeypatch)
    update_pipeline_definition(
        db_session,
        project=project,
        definition_id=current.definition_id,
        body=ManagedPipelineDefinitionUpdate(triggers=[_SCHEDULE]),
        actor_id=project.owner_id,
    )
    db_session.commit()
    actor = run_actor(db_session, project, _scheduled_run(db_session, current))
    assert actor == project.owner_id
    deliver_as(actor)
    db_session.commit()


def test_administrator_can_assign_the_owner_alongside_a_behaviour_edit(
    db_session, project, normal_user, monkeypatch
):
    editor = _editor(db_session, project, normal_user)
    current, _deliver_as = _export_restricted_delivery(db_session, project, monkeypatch)
    update_pipeline_definition(
        db_session,
        project=project,
        definition_id=current.definition_id,
        body=ManagedPipelineDefinitionUpdate(triggers=[_SCHEDULE], owner_id=editor.id),
        actor_id=project.owner_id,
        actor_is_administrator=True,
    )
    db_session.commit()
    actor = run_actor(db_session, project, _scheduled_run(db_session, current))
    assert actor == editor.id
