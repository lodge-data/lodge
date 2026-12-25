"""Operation-run API helpers enforce canonical record access.

The run subject gate and the batched run read are request-path helpers in
``backend.api.ontology``; they run on the caller's governed session.
"""

from __future__ import annotations

import pytest
from fastapi import HTTPException
from sqlmodel import Session

from backend.api.ontology.operation_graph_visibility import load_caller_entities
from backend.api.ontology.operation_subjects import (
    enforce_operation_entity_subject,
    enforce_operation_run_subject,
)
from backend.api.ontology.operations_context import (
    _render_entity_contexts,
    _run_reads_with_context,
)
from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.operations import derive_editable_surface
from backend.modules.ontology.operations.protected_values import withheld_record_ids
from backend.modules.permissions.data_access.record_admission import hidden_ids
from backend.tests.integration.access.test_operation_runs_access import (
    _as,
    _protect_property,
    _runs_world,
)
from backend.tests.integration.access.test_operation_runs_access import member as member
from backend.tests.support.guest_access import grant_principal

pytestmark = pytest.mark.integration


def test_run_subject_refuses_unreadable_targets_and_write_only_restrictions(
    db_session: Session, project: Project, admin_user: User, member: User
) -> None:
    _, runs, defined = _runs_world(db_session, project, admin_user)

    with _as(project, member):
        enforce_operation_run_subject(db_session, run=runs["open"], operation="write")
        with pytest.raises(HTTPException) as hidden:
            enforce_operation_run_subject(db_session, run=runs["staff"], operation="read")
        assert hidden.value.status_code == 404
        # An operation-only restriction leaves the ordinary read intact ...
        enforce_operation_run_subject(db_session, run=runs["write_only"], operation="read")
        # ... and refuses the write exactly like a missing record.
        with pytest.raises(HTTPException) as refused:
            enforce_operation_run_subject(db_session, run=runs["write_only"], operation="write")
        assert refused.value.status_code == 404
        assert refused.value.detail == "operation run not found"
        target = db_session.get(Entity, runs["write_only"].target_entity_id)
        assert target is not None
        with pytest.raises(HTTPException):
            enforce_operation_entity_subject(
                db_session, entity=target, operation="write", detail="operation target not found"
            )
        # The bulk review admits its whole batch in one probe with the same answer.
        assert hidden_ids(
            db_session,
            project.id,
            AssetKind.ENTITY,
            [run.target_entity_id for run in runs.values()],
            "write",
        ) == {runs["staff"].target_entity_id, runs["write_only"].target_entity_id}

    with _as(project, member) as principal:
        grant_principal(db_session, defined, principal, "staff", "editors")
        enforce_operation_run_subject(db_session, run=runs["staff"], operation="read")
        enforce_operation_run_subject(db_session, run=runs["write_only"], operation="write")


def test_run_reads_withhold_values_and_errors_of_protected_targets(
    db_session: Session, project: Project, admin_user: User, member: User
) -> None:
    operation_type, runs, defined = _runs_world(db_session, project, admin_user)
    run = runs["open"]
    target = db_session.get(Entity, run.target_entity_id)
    assert target is not None
    _protect_property(db_session, defined, target, "subject", "staff")
    run.error = "recipient 'Subject Open' is not an address"
    run.result = {"echo": "Subject Open"}
    db_session.add(run)
    db_session.flush()

    with _as(project, member):
        entities = load_caller_entities(db_session, [target.id])
        renders = _render_entity_contexts(db_session, entities)
        assert withheld_record_ids(db_session, AssetKind.ENTITY, [target.id]) == {target.id}
        assert "subject" not in renders.rendered[target.id]["properties"]
        surface = derive_editable_surface(
            operation_type,
            run,
            target,
            rendered_properties=renders.rendered[target.id]["properties"],
            values_withheld=target.id in renders.withheld_ids,
        )
        fields = {field.name: field for field in surface.target_properties}
        assert fields["subject"].readonly is True
        assert fields["subject"].value is None
        assert fields["body"].readonly is False
        [read] = _run_reads_with_context(
            db_session, [run], caller_capabilities=BUILTIN_ROLE_CAPABILITIES["viewer"]
        )
    assert read.error is not None and "Subject Open" not in read.error
    assert read.result == {}
    assert read.parameters_withheld is True

    with _as(project, member) as principal:
        grant_principal(db_session, defined, principal, "staff")
        entities = load_caller_entities(db_session, [target.id])
        renders = _render_entity_contexts(db_session, entities)
        assert renders.rendered[target.id]["properties"]["subject"] == "Subject Open"
        assert renders.withheld_ids == set()
