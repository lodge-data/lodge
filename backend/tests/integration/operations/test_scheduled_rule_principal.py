"""A scheduler's owner connection cannot supply rule-owner content authority."""

import uuid

from sqlalchemy import delete, text
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.events.domain_events import DomainEvent
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.models.projects.projects import Project
from backend.modules.ontology.rules.evaluate import evaluate_rule
from backend.tests.integration.access.test_operation_runs_access import _as, _protect_property
from backend.tests.support.guest_access import define_dimension, grant_principal
from backend.tests.unit.operations.test_operational_rules_core import _rule, _seed


def test_scheduler_uses_a_fresh_governed_owner_transaction(owner_engine, engine, monkeypatch):
    from backend.tests.support.database_fixtures import DEFAULT_TEST_TENANT_ID
    from backend.workers import runtime

    monkeypatch.setattr(runtime, "get_session", lambda: Session(engine))
    owner_id, project_id = uuid.uuid4(), uuid.uuid4()
    try:
        with Session(owner_engine) as seed:
            owner = User(
                id=owner_id,
                tenant_id=DEFAULT_TEST_TENANT_ID,
                email=f"rule-owner-{owner_id}@test.local",
                display_name="Rule owner",
                is_active=True,
            )
            project = Project(
                id=project_id,
                tenant_id=DEFAULT_TEST_TENANT_ID,
                owner_id=owner_id,
                name="Scheduled rule authority",
            )
            seed.add(owner)
            seed.flush()
            seed.add(project)
            seed.flush()
            with _as(project, owner):
                entity = _seed(seed, project)
                rule = _rule(seed, project, owner)
                keys = define_dimension(seed, project, "scheduled-input", ["staff"])
                _protect_property(seed, keys, entity, "owner", "staff")
                seed.execute(text("SET ROLE NONE"))
            entity_id = entity.id
            seed.commit()
            refused = evaluate_rule(seed, rule=rule, entity=entity, occurrence_key="tick")
            assert not refused.fired and "values you can't read" in refused.reason
            assert refused.operation_run_id is None
            with _as(project, owner) as principal:
                grant_principal(seed, keys, principal, "staff")
                seed.execute(text("SET ROLE NONE"))
            seed.commit()
            admitted = evaluate_rule(seed, rule=rule, entity=entity, occurrence_key="tick")
            assert admitted.fired and admitted.planned_parameters == {"assignee": "ops"}
            # The outer sweep has not committed; the independent governed
            # transaction already made the occurrence and operation durable.
            with Session(engine) as observer, _as(project, owner):
                run = observer.get(OntologyOperationRun, admitted.operation_run_id)
                assert run is not None and run.target_entity_id == entity_id
                assert run.proposed_by == owner_id and run.parameters["assignee"] == "ops"
    finally:
        with Session(owner_engine) as cleanup:
            cleanup.execute(delete(DomainEvent).where(DomainEvent.actor_id == owner_id))
            cleanup.execute(delete(Project).where(Project.id == project_id))
            cleanup.execute(delete(User).where(User.id == owner_id))
            cleanup.commit()
