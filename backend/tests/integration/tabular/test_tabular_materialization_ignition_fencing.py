"""The worker fences operational state ignition by bounded durable pages."""

from __future__ import annotations

import uuid
from contextlib import nullcontext

import pytest
from sqlmodel import Session, col, select

import backend.modules.ontology.projection.runner as projection_runner
import backend.workers.runtime as worker_runtime
import backend.workers.tabular_materialization as materialization_worker
from backend.core.ops import drain_lease
from backend.models.access.users import User
from backend.models.events.domain_events import DomainEvent
from backend.models.events.operational_map_events import OperationalMapEvent
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    EntityTypeDefinition,
)
from backend.models.knowledge.ontology_operations import (
    OntologyObjectState,
    OntologyObjectStateTransition,
)
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.events.bus import subscription
from backend.modules.ontology.projection.async_runs import enqueue_materialization_run
from backend.modules.ontology.tabular_mapping.common import MappingValidation
from backend.modules.ontology.tabular_mapping.materialization import postprocessing
from backend.modules.ontology.tabular_mapping.materialization.postprocessing import (
    finalize_materialized_entity_views,
)
from backend.modules.ontology.tabular_mapping.materialization.state import MaterializedRows
from backend.modules.ontology.tabular_mapping.materialization.terminal_state import (
    MaterializationTerminalState,
)
from backend.tests.support.acting_person import acting_as
from backend.tests.support.database_fixtures import DEFAULT_TEST_TENANT_ID
from backend.tests.unit.tabular.test_tabular_materialization_run_lifecycle import _queued_run

pytestmark = pytest.mark.integration


def test_worker_ignition_checkpoint_preserves_events_across_retry(
    engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A crash in page two leaves page one and retries page two exactly once."""

    monkeypatch.setattr(postprocessing, "_FINALIZE_ENTITY_CHUNK", 1)
    owner_id = uuid.uuid4()
    with Session(engine) as setup, acting_as(owner_id, DEFAULT_TEST_TENANT_ID):
        owner = User(
            id=owner_id,
            email=f"ignition-fence-{id(setup)}@test.local",
            display_name="Ignition fence",
            tenant_id=DEFAULT_TEST_TENANT_ID,
        )
        setup.add(owner)
        setup.flush()
        project = Project(
            tenant_id=DEFAULT_TEST_TENANT_ID,
            name=f"Ignition fence {id(setup)}",
            owner_id=owner.id,
        )
        setup.add(project)
        setup.commit()
        setup.refresh(project)
        run = _queued_run(setup, project, suffix="-ignition-retry")
        setup.add(
            EntityTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name="basketball_team",
                display_name="Basketball team",
                stratum=STRATUM_OPERATIONAL,
                operational_config={
                    "enabled": True,
                    "initial_state": "new",
                    "states": [{"name": "new", "display_name": "New"}],
                },
            )
        )
        entities = [
            Entity(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type="basketball_team",
                canonical_name=f"Ignition team {index}",
                properties={},
            )
            for index in range(2)
        ]
        setup.add_all(entities)
        setup.commit()
        tenant_id = project.tenant_id
        actor_id = project.owner_id
        run_id = run.id
        mapping_id = run.mapping_id
        datatable_id = run.datatable_id
        entity_ids = [entity.id for entity in entities]
    validation = MappingValidation(
        entity_type="basketball_team",
        identity_columns=["team_identity_key"],
        name_column=None,
        property_mappings=[],
        relationship_mappings=[],
        profile_consolidation_mode="deferred",
    )
    attempts = 0
    ignition_calls = 0
    ignition_timings: list[dict[str, float]] = []
    original_initialize = postprocessing.initialize_operational_states

    def initialize_with_page_two_crash(*args, **kwargs) -> int:
        nonlocal ignition_calls
        ignition_calls += 1
        entered = original_initialize(*args, **kwargs)
        if attempts == 1 and ignition_calls == 2:
            raise RuntimeError("crash before second ignition checkpoint")
        return entered

    monkeypatch.setattr(
        postprocessing,
        "initialize_operational_states",
        initialize_with_page_two_crash,
    )

    def projection_with_retry(
        session: Session,
        *,
        mapping: TabularOntologyMapping,
        existing_run: TabularOntologyMaterializationRun,
        deferred_terminal_state: MaterializationTerminalState,
        phase_checkpoint,
        **_kwargs,
    ) -> TabularOntologyMaterializationRun:
        nonlocal attempts
        attempts += 1
        rows = MaterializedRows(
            pending_run_entities=[
                {
                    "entity_id": entity_id,
                    "is_new": True,
                    "changed": False,
                    "property_purged": False,
                    "compiled_existing": False,
                }
                for entity_id in entity_ids
            ],
            entity_count=len(entity_ids),
        )
        stage_timings: dict[str, float] = {}
        ignition_timings.append(stage_timings)
        finalize_materialized_entity_views(
            session,
            mapping=mapping,
            validation=validation,
            tenant_id=tenant_id,
            row_result=rows,
            run=existing_run,
            actor_id=actor_id,
            profile_materializer=lambda *_args, **_kwargs: None,
            progress_callback=None,
            stage_timings_sec=stage_timings,
            phase_checkpoint=phase_checkpoint,
        )
        deferred_terminal_state.record("completed")
        return existing_run

    def worker_session_factory() -> Session:
        return Session(engine)

    monkeypatch.setattr(worker_runtime, "get_session", worker_session_factory)
    monkeypatch.setattr(worker_runtime, "refresh_settings_overrides", lambda: None)
    monkeypatch.setattr(
        projection_runner,
        "run_tabular_mapping_projection",
        projection_with_retry,
    )
    monkeypatch.setattr(drain_lease, "hold_drain_lease", lambda *_a, **_k: nullcontext())
    seen_events: list[DomainEvent] = []

    with subscription(seen_events.append), acting_as(owner_id, DEFAULT_TEST_TENANT_ID):
        with pytest.raises(RuntimeError, match="second ignition checkpoint"):
            materialization_worker.run_tabular_materialization_actor.fn(str(run_id))

        first_entity_id, second_entity_id = entity_ids
        with Session(engine) as verify:
            assert (
                len(
                    verify.exec(
                        select(OntologyObjectState).where(
                            col(OntologyObjectState.entity_id) == first_entity_id
                        )
                    ).all()
                )
                == 1
            )
            assert (
                verify.exec(
                    select(OntologyObjectState).where(
                        col(OntologyObjectState.entity_id) == second_entity_id
                    )
                ).first()
                is None
            )
            assert (
                len(
                    verify.exec(
                        select(OntologyObjectStateTransition).where(
                            col(OntologyObjectStateTransition.entity_id) == first_entity_id
                        )
                    ).all()
                )
                == 1
            )
            assert (
                verify.exec(
                    select(OntologyObjectStateTransition).where(
                        col(OntologyObjectStateTransition.entity_id) == second_entity_id
                    )
                ).first()
                is None
            )
            events = verify.exec(
                select(DomainEvent).where(
                    col(DomainEvent.verb) == "ontology.object.state_changed",
                    col(DomainEvent.asset_id).in_(entity_ids),
                )
            ).all()
            assert {event.asset_id for event in events} == {first_entity_id}
            assert (
                len(
                    verify.exec(
                        select(OperationalMapEvent).where(
                            col(OperationalMapEvent.domain_event_id) == events[0].id
                        )
                    ).all()
                )
                == 1
            )
        assert len(seen_events) == 1

        with Session(engine) as verify:
            mapping = verify.get(TabularOntologyMapping, mapping_id)
            datatable = verify.get(DataTable, datatable_id)
            assert mapping is not None
            assert datatable is not None
            retry = enqueue_materialization_run(
                verify,
                mapping=mapping,
                datatable=datatable,
                tenant_id=tenant_id,
                actor_id=actor_id,
                force_rebuild=True,
            )
            retry_id = retry.id
            verify.commit()
        materialization_worker.run_tabular_materialization_actor.fn(str(retry_id))

    assert attempts == 2
    assert ignition_calls == 4
    assert ignition_timings[0]["phase_commit.object_state_ignition"] >= 0
    assert ignition_timings[1]["phase_commit.object_state_ignition"] >= 0
    assert len(seen_events) == 2
    with Session(engine) as verify, acting_as(owner_id, DEFAULT_TEST_TENANT_ID):
        assert (
            len(
                verify.exec(
                    select(OntologyObjectState).where(
                        col(OntologyObjectState.entity_id).in_(entity_ids)
                    )
                ).all()
            )
            == 2
        )
        assert (
            len(
                verify.exec(
                    select(OntologyObjectStateTransition).where(
                        col(OntologyObjectStateTransition.entity_id).in_(entity_ids)
                    )
                ).all()
            )
            == 2
        )
        assert (
            len(
                verify.exec(
                    select(DomainEvent).where(
                        col(DomainEvent.verb) == "ontology.object.state_changed",
                        col(DomainEvent.asset_id).in_(entity_ids),
                    )
                ).all()
            )
            == 2
        )
        assert (
            len(
                verify.exec(
                    select(OperationalMapEvent).where(
                        col(OperationalMapEvent.domain_event_id).in_(
                            select(DomainEvent.id).where(
                                col(DomainEvent.verb) == "ontology.object.state_changed",
                                col(DomainEvent.asset_id).in_(entity_ids),
                            )
                        )
                    )
                ).all()
            )
            == 2
        )
