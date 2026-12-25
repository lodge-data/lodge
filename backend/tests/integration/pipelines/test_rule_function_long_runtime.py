"""Long function decisions run outside source locks and revalidate before effects."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text
from sqlmodel import Session, select

from backend.core.middleware.principal_context import principal_scope
from backend.core.runtime import Claimed, RunLeaseLost
from backend.models.access.users import User
from backend.models.automation import Function
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_timeseries_observations import EntityTimeSeriesObservation
from backend.models.knowledge.ontology_operation_executions import OntologyOperationExecution
from backend.models.knowledge.ontology_operations import (
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.operations.errors import (
    OperationPolicyError,
    OperationValidationError,
)
from backend.modules.ontology.operations.execution_worker import (
    claim_operation_execution,
    execute_claimed_operation,
)
from backend.modules.ontology.rules.evaluate import evaluate_rule
from backend.modules.ontology.rules.occurrence import state_entered_key
from backend.tests.support.database_fixtures import FIXTURE_READER, ensure_fixture_reader
from backend.tests.unit.operations.test_operational_rules_core import _TRIAGED, _rule, _seed


@pytest.fixture
def long_rule(engine, owner_engine, monkeypatch, request):
    from backend.core.runtime import sessions
    from backend.modules.ontology.operations import execution_run_kind, function_cancellation

    ensure_fixture_reader(owner_engine)
    monkeypatch.setattr(execution_run_kind, "dispatch_operation_execution", lambda **_: None)
    monkeypatch.setattr(function_cancellation, "get_session", lambda: Session(engine))
    monkeypatch.setattr(sessions, "progress_session", lambda: Session(engine))
    project_id = user_id = None
    with principal_scope(FIXTURE_READER):
        try:
            with Session(engine) as session:
                user = User(
                    email=f"long-{uuid.uuid4()}@test.local", display_name="Operator", is_admin=True
                )
                session.add(user)
                session.flush()
                project = Project(name="Long rule function", owner_id=user.id)
                session.add(project)
                session.flush()
                project_id, user_id = project.id, user.id
                entity = _seed(session, project)
                observation = EntityTimeSeriesObservation(
                    tenant_id=project.tenant_id,
                    project_id=project.id,
                    entity_id=entity.id,
                    property_name="temperature",
                    observed_at=datetime.now(timezone.utc) - timedelta(minutes=1),
                    value=20,
                    value_type="number",
                    deduplication_key=uuid.uuid4().hex,
                    evidence="Test measurement",
                )
                function = Function(
                    tenant_id=project.tenant_id,
                    project_id=project.id,
                    name="long decision",
                    source_code='def run(context):\n    return {"outputs": []}\n',
                )
                session.add_all([observation, function])
                session.flush()
                rule = _rule(
                    session,
                    project,
                    user,
                    effect_kind="execute_operation",
                    approval_policy={"requires_approval": False, "allow_auto_execute": True},
                    effect_schema=_TRIAGED,
                    parameter_bindings={},
                )
                operation = session.get(OntologyOperationTypeDefinition, rule.operation_type_id)
                operation.execution_adapter = "function"
                operation.adapter_config = {
                    "function_id": str(function.id),
                    "max_runtime_seconds": 120,
                    "graph_snapshot": {
                        "max_hops": 1,
                        "timeseries_property_fields": {"church": ["temperature"]},
                    },
                }
                if getattr(request, "param", None) == "save_tables":
                    operation.adapter_config["save_tables"] = True
                    function.source_code = (
                        "def run(context):\n"
                        "    assert context['run']['dry_run'] is False\n"
                        "    return {'outputs': [{'asset_kind': 'datatable', "
                        "'rows': [{'day': 1}]}]}\n"
                    )
                    session.add(function)
                session.add(operation)
                session.flush()
                result = evaluate_rule(
                    session,
                    rule=rule,
                    entity=entity,
                    actor_id=user.id,
                    occurrence_key=state_entered_key(
                        entity_id=entity.id,
                        to_state="drafting",
                        entered_at=datetime.now(timezone.utc),
                    ),
                )
                execution = session.exec(
                    select(OntologyOperationExecution).where(
                        OntologyOperationExecution.operation_run_id == result.operation_run_id
                    )
                ).one()
                ids = {
                    "execution": execution.id,
                    "run": result.operation_run_id,
                    "entity": entity.id,
                    "observation": observation.id,
                    "function": function.id,
                    "user": user.id,
                }
                session.commit()
            with Session(engine) as session:
                claim = claim_operation_execution(session, execution_id=ids["execution"])
                assert isinstance(claim, Claimed)
                session.commit()
            yield ids, claim.lease_token
        finally:
            if project_id is not None:
                with Session(owner_engine) as session:
                    session.execute(
                        text("DELETE FROM domain_events WHERE project_id=:id"), {"id": project_id}
                    )
                    session.execute(
                        text("DELETE FROM asset_edges WHERE created_by=:id"), {"id": user_id}
                    )
                    session.execute(text("DELETE FROM projects WHERE id=:id"), {"id": project_id})
                    session.execute(text("DELETE FROM users WHERE id=:id"), {"id": user_id})
                    session.commit()


def _execute(engine, execution_id, token):
    with Session(engine) as session:
        execute_claimed_operation(
            session,
            execution_id=execution_id,
            lease_token=token,
            lease_check=lambda: None,
            prepare_terminalization=lambda: None,
        )


@pytest.mark.parametrize(
    "change", ["none", "target", "observation", "function", "actor", "cancel", "lease"]
)
def test_long_rule_releases_locks_and_refuses_stale_effects(
    long_rule, engine, owner_engine, monkeypatch, change
):
    ids, token = long_rule

    def compute(_session, *, inputs, runtime_seconds, packages_ready, **_kwargs):
        assert runtime_seconds == 120
        with owner_engine.connect() as other:
            assert other.execute(
                text(
                    "SELECT status, stage FROM operation_progress "
                    "WHERE operation_id=:id AND operation_kind='rule_function'"
                ),
                {"id": ids["run"]},
            ).one() == ("running", "preparing")
        packages_ready()
        root = inputs[1]["entities"][0]
        assert root["timeseries_snapshot"]["values"][0]["value"] == 20
        with owner_engine.begin() as other:
            status, stage = other.execute(
                text(
                    "SELECT status, stage FROM operation_progress "
                    "WHERE operation_id=:id AND operation_kind='rule_function'"
                ),
                {"id": ids["run"]},
            ).one()
            assert (status, stage) == ("running", "executing")
            other.execute(text("SET LOCAL lock_timeout='200ms'"))
            other.execute(
                text("SELECT id FROM entities WHERE id=:id FOR UPDATE NOWAIT"),
                {"id": ids["entity"]},
            ).one()
            if change == "target":
                other.execute(
                    text("UPDATE entities SET canonical_name='Changed' WHERE id=:id"),
                    {"id": ids["entity"]},
                )
            elif change == "observation":
                other.execute(
                    text(
                        "UPDATE entity_timeseries_observations SET value='21'::jsonb WHERE id=:id"
                    ),
                    {"id": ids["observation"]},
                )
            elif change == "function":
                other.execute(
                    text(
                        "UPDATE functions SET package_requirements='[\"numpy\"]'::jsonb "
                        "WHERE id=:id"
                    ),
                    {"id": ids["function"]},
                )
            elif change == "actor":
                other.execute(
                    text("UPDATE users SET is_active=false WHERE id=:id"), {"id": ids["user"]}
                )
            elif change == "cancel":
                other.execute(
                    text(
                        "UPDATE ontology_operation_executions SET cancel_requested_at=now() "
                        "WHERE id=:id"
                    ),
                    {"id": ids["execution"]},
                )
            elif change == "lease":
                other.execute(
                    text(
                        "UPDATE ontology_operation_executions SET lease_token=:token WHERE id=:id"
                    ),
                    {"id": ids["execution"], "token": uuid.uuid4()},
                )
        return {"outputs": []}

    monkeypatch.setattr(
        "backend.modules.managed_pipelines.function_runtime.preview_function_source", compute
    )
    if change in {"target", "observation", "function", "actor", "lease"}:
        with pytest.raises((OperationValidationError, OperationPolicyError, RunLeaseLost)):
            _execute(engine, ids["execution"], token)
    else:
        _execute(engine, ids["execution"], token)
    with Session(engine) as session:
        run = session.get(OntologyOperationRun, ids["run"])
        entity = session.get(Entity, ids["entity"])
        assert (entity.properties or {}).get("triage") == ("done" if change == "none" else None)
        if change == "none":
            assert run.status == "succeeded"
            execution = session.get(OntologyOperationExecution, ids["execution"])
            assert execution.work_units_done == 2
        elif change == "cancel":
            assert run.status == "cancelled"
