"""Proposing and executing an action on a branch, where access holds new records.

Proposing on a branch forks a Main target into a branch working copy. When a
classification rule selects the target's type, that new copy is held from every
transaction but its writer until the governance pass classifies it. The create
route used to commit the approved run and then execute it in a fresh
transaction, which found its own target hidden and answered 404 "operation run
not found", leaving the run approved and never executed.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session

from backend.models.project_branches import ProjectBranch
from backend.modules.permissions.data_access.rule_store import create_rule
from backend.modules.permissions.data_access.rules import (
    ConstantValues,
    GrantRule,
    GrantScope,
    PrincipalSelector,
)
from backend.tests.api.ontology.test_ontology_create_governed_types import _holds
from backend.tests.api.ontology.test_ontology_create_governed_types import governed as governed
from backend.tests.integration.access.test_access_rules_engine import _actor, _run
from backend.tests.support.data_access import access_fixture as access_fixture

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def _branch(owner_engine, project_id: uuid.UUID, tenant_id: uuid.UUID) -> uuid.UUID:
    with Session(owner_engine) as owner:
        branch = ProjectBranch(
            tenant_id=tenant_id,
            project_id=project_id,
            name=f"Touchpoints {uuid.uuid4().hex[:6]}",
            clock_at=datetime.now(timezone.utc),
        )
        owner.add(branch)
        owner.commit()
        return branch.id


def _grant_everyone(owner_engine, f) -> None:
    """The caller reads every athlete, as a project Editor does."""
    with Session(owner_engine) as owner:
        create_rule(
            owner,
            f.project,
            _actor(f),
            name="Caller sees every athlete",
            rule=GrantRule(
                selector=PrincipalSelector(
                    source="direct", principal_kind="user", principal_id=f.principal.principal_id
                ),
                scopes=(
                    GrantScope(
                        dimension_id=f.dimension, values=ConstantValues(values=("everyone",))
                    ),
                ),
            ),
        )
        owner.commit()


def _cleanup(owner_engine, project_id: uuid.UUID) -> None:
    with owner_engine.begin() as connection:
        # Teardown removes the branch's ledger, which branch guards protect
        # from ordinary writers.
        connection.execute(text("SET LOCAL session_replication_role = replica"))
        for statement in (
            "DELETE FROM ontology_operation_events WHERE project_id=:p",
            "DELETE FROM ontology_object_state_transitions WHERE project_id=:p",
            "DELETE FROM ontology_object_states WHERE project_id=:p",
            "DELETE FROM ontology_operation_executions WHERE project_id=:p",
            "DELETE FROM ontology_operation_runs WHERE project_id=:p",
            "DELETE FROM ontology_operation_type_revisions WHERE project_id=:p",
            "DELETE FROM ontology_operation_type_definitions WHERE project_id=:p",
            "DELETE FROM project_branch_changes WHERE project_id=:p",
            "DELETE FROM project_branches WHERE project_id=:p",
        ):
            connection.execute(text(statement), {"p": project_id})


def test_branch_proposal_executes_on_the_working_copy_it_forked(
    client: TestClient, owner_engine, governed
) -> None:
    f, headers = governed
    _grant_everyone(owner_engine, f)
    athlete = client.post(
        "/api/ontology/entities",
        headers=headers,
        json={
            "project_id": str(f.project),
            "entity_type": "athlete_record",
            "canonical_name": f"Athlete {uuid.uuid4().hex[:6]}",
        },
    )
    assert athlete.status_code == 201, athlete.text
    main_id = athlete.json()["id"]
    _run(owner_engine)
    assert _holds(owner_engine, f.project) == set()
    operation_type = client.post(
        "/api/ontology/operation-types",
        headers=headers,
        json={
            "project_id": str(f.project),
            "name": "mark_contacted",
            "display_name": "Mark contacted",
            "target_entity_type": "athlete_record",
            "approval_policy": {
                "requires_approval": False,
                "required_role": "editor",
                "allow_auto_execute": True,
            },
            "execution_adapter": "noop",
        },
    )
    assert operation_type.status_code == 201, operation_type.text
    branch_id = _branch(owner_engine, f.project, f.tenant)
    try:
        response = client.post(
            f"/api/ontology/operation-runs?project_id={f.project}",
            headers={**headers, "X-Lodge-Branch-Id": str(branch_id)},
            json={
                "operation_type_id": operation_type.json()["id"],
                "target_entity_id": main_id,
                "parameters": {},
                "execute": True,
            },
        )

        assert response.status_code == 201, response.text
        run = response.json()
        assert run["status"] == "succeeded"
        # The run acted on a branch working copy that is still held: the case
        # a second transaction could not see.
        working_copy = uuid.UUID(run["target_entity_id"])
        assert working_copy != uuid.UUID(main_id)
        assert working_copy in _holds(owner_engine, f.project)
        with Session(owner_engine) as owner:
            status = owner.execute(
                text("SELECT status, project_branch_id FROM ontology_operation_runs WHERE id=:r"),
                {"r": run["id"]},
            ).one()
        assert tuple(status) == ("succeeded", branch_id)
    finally:
        _cleanup(owner_engine, f.project)
