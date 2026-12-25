"""Entity success cannot certify missing or obsolete typed index coverage."""

import pytest
from sqlmodel import select

import backend.modules.ontology.projection.materialization_run_kind as run_kind
from backend.core.runtime import Claimed, claim_run
from backend.models.knowledge.ontology_property_definitions import OntologyPropertyDefinition
from backend.models.knowledge.ontology_property_values import OntologyPropertyValue
from backend.models.tables.tabular_property_index import TabularOntologyPropertyIndexRun
from backend.modules.ontology.tabular_mapping.property_index_coverage import COVERAGE_OPTION
from backend.modules.ontology.tabular_mapping.property_index_recovery import (
    POST_COMMIT_PROPERTY_INDEX_DISPATCHES,
)
from backend.modules.ontology.tabular_mapping.property_index_runs import PROPERTY_INDEX_RUN_KIND
from backend.tests.integration.ontology.test_property_index_recovery import _admit, _fixture
from backend.tests.unit.tabular.test_tabular_property_index_runs import _Lease
from backend.workers.tabular_property_index import execute_property_index_run

pytestmark = pytest.mark.integration


def _execute(session, session_factory, monkeypatch, child):
    monkeypatch.setattr("backend.workers.runtime.get_session", session_factory)
    monkeypatch.setattr("backend.workers.tabular_property_index.progress_session", session_factory)
    claim = claim_run(session, PROPERTY_INDEX_RUN_KIND, child.id)
    assert isinstance(claim, Claimed)
    session.commit()
    execute_property_index_run(run_id=child.id, lease=_Lease(), lease_token=claim.lease_token)
    session.expire_all()
    assert child.status == "completed"


def test_completed_legacy_child_repairs_all_unchanged_entities_then_true_noop(
    db_session,
    session_factory,
    project,
    monkeypatch,
):
    parent, old, mapping, table = _fixture(db_session, project, monkeypatch)
    definition = OntologyPropertyDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="label",
        value_type="text",
    )
    db_session.add(definition)
    # Simulate legacy child success over only changed entities: the entity
    # records exist, but no typed coverage certificate or sidecar rows exist.
    old.status = "completed"
    old.rows_processed = old.rows_total
    options = dict(parent.execution_options)
    options.pop("property_index_work")
    parent.execution_options = options
    db_session.add_all([parent, old])
    db_session.commit()
    _admit(db_session, parent, mapping, table)
    child_id, _ = next(iter(db_session.info.pop(POST_COMMIT_PROPERTY_INDEX_DISPATCHES)))
    child = db_session.get(TabularOntologyPropertyIndexRun, child_id)
    assert child.replaces_run_id == old.id and child.rows_total == 2
    assert child.rows_processed == 0 and child.cursor_entity_id is None
    assert parent.execution_options["property_index_work"]["selection"] == "full"
    _execute(db_session, session_factory, monkeypatch, child)
    assert len(db_session.exec(select(OntologyPropertyValue)).all()) == 2
    assert parent.execution_options[COVERAGE_OPTION]["child_run_id"] == str(child.id)
    _admit(db_session, parent, mapping, table)
    assert not db_session.info.get(POST_COMMIT_PROPERTY_INDEX_DISPATCHES)


def test_definition_change_resets_full_selection_and_reparses_values(
    db_session,
    session_factory,
    project,
    monkeypatch,
):
    from backend.models.knowledge.entities import Entity

    parent, old, mapping, table = _fixture(db_session, project, monkeypatch)
    definition = OntologyPropertyDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="label",
        value_type="text",
    )
    db_session.add(definition)
    for entity in db_session.exec(select(Entity)).all():
        entity.properties = {"label": "123"}
        db_session.add(entity)
    # Definitions changed after the initial selection was certified: first
    # repair makes the current generation match the actual parser inputs.
    old.status = "failed"
    db_session.add(old)
    db_session.commit()
    _admit(db_session, parent, mapping, table)
    child_id, _ = next(iter(db_session.info.pop(POST_COMMIT_PROPERTY_INDEX_DISPATCHES)))
    child = db_session.get(TabularOntologyPropertyIndexRun, child_id)
    _execute(db_session, session_factory, monkeypatch, child)
    first_generation = child.scratch_generation
    definition.value_type = "number"
    db_session.add(definition)
    db_session.commit()
    _admit(db_session, parent, mapping, table)
    successor_id, _ = next(iter(db_session.info.pop(POST_COMMIT_PROPERTY_INDEX_DISPATCHES)))
    successor = db_session.get(TabularOntologyPropertyIndexRun, successor_id)
    assert successor.scratch_generation != first_generation
    assert successor.rows_total == 2 and successor.rows_processed == 0
    _execute(db_session, session_factory, monkeypatch, successor)
    values = db_session.exec(select(OntologyPropertyValue)).all()
    assert len(values) == 2 and all(
        v.value_number == 123 and v.value_type == "number" for v in values
    )


def test_existing_writer_repairs_stale_parsed_column_without_raw_change(db_session, project):
    from backend.models.knowledge.entities import Entity
    from backend.modules.ontology.property_values.entity_bulk import (
        sync_existing_entity_property_values,
    )

    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="fixture",
        canonical_name="A",
        properties={"amount": "123"},
    )
    definition = OntologyPropertyDefinition(
        tenant_id=project.tenant_id, project_id=project.id, name="amount", value_type="number"
    )
    db_session.add_all([entity, definition])
    db_session.flush()
    kwargs = dict(tenant_id=project.tenant_id, project_id=project.id, entity_ids=[entity.id])
    assert sync_existing_entity_property_values(db_session, **kwargs) == 1
    row = db_session.exec(select(OntologyPropertyValue)).one()
    row.value_number = 999
    db_session.add(row)
    db_session.flush()
    assert sync_existing_entity_property_values(db_session, **kwargs) == 1
    db_session.refresh(row)
    assert row.value_number == 123
    assert sync_existing_entity_property_values(db_session, **kwargs) == 0


def test_other_mapping_debt_survives_unchanged_admission_and_blocks_while_recovering(
    db_session,
    session_factory,
    project,
    monkeypatch,
):
    from backend.models.assets.graph_executions import AssetGraphExecution
    from backend.modules.ontology.tabular_mapping.graph_refresh_dependency import (
        GRAPH_REFRESH_OPTION,
        graph_refresh_dependencies_ready,
    )

    first, first_child, first_mapping, first_table = _fixture(db_session, project, monkeypatch)
    second, second_child, second_mapping, second_table = _fixture(db_session, project, monkeypatch)
    second_child.status = "failed"
    db_session.add(second_child)
    db_session.commit()
    _execute(db_session, session_factory, monkeypatch, first_child)
    _admit(db_session, first, first_mapping, first_table)
    assert not db_session.info.get(POST_COMMIT_PROPERTY_INDEX_DISPATCHES)
    assert second.execution_options[GRAPH_REFRESH_OPTION]["state"] == "waiting"
    assert second_child.is_current and second_child.status == "failed"
    graph_query = select(AssetGraphExecution).where(
        AssetGraphExecution.asset_key == "network_graph_projection",
        AssetGraphExecution.partition_key == str(project.id),
        graph_refresh_dependencies_ready(),
    )
    # The failed child cannot finish, so it no longer holds the graph back.
    assert db_session.exec(graph_query).all()
    _admit(db_session, second, second_mapping, second_table)
    child_id, _ = next(iter(db_session.info.pop(POST_COMMIT_PROPERTY_INDEX_DISPATCHES)))
    successor = db_session.get(TabularOntologyPropertyIndexRun, child_id)
    # Recovery repoints the debt at its replacement, which blocks while it works.
    assert second.execution_options[GRAPH_REFRESH_OPTION]["child_run_id"] == str(successor.id)
    assert db_session.exec(graph_query).all() == []
    _execute(db_session, session_factory, monkeypatch, successor)
    assert second.execution_options[GRAPH_REFRESH_OPTION]["state"] == "enqueued"
    assert db_session.exec(graph_query).all()


def test_changed_definition_during_worker_cannot_certify_partial_parse(
    db_session,
    session_factory,
    project,
    monkeypatch,
):
    import backend.modules.ontology.tabular_mapping.property_index_runs as runs

    parent, child, mapping, table = _fixture(db_session, project, monkeypatch)
    real_page = runs.property_index_entity_page

    def changed_at_end(session, run):
        page = real_page(session, run)
        if not page.entity_ids:
            session.add(
                OntologyPropertyDefinition(
                    tenant_id=project.tenant_id,
                    project_id=project.id,
                    name="label",
                    value_type="text",
                )
            )
            session.flush()
        return page

    monkeypatch.setattr(runs, "property_index_entity_page", changed_at_end)
    monkeypatch.setattr("backend.workers.runtime.get_session", session_factory)
    monkeypatch.setattr("backend.workers.tabular_property_index.progress_session", session_factory)
    claim = claim_run(db_session, PROPERTY_INDEX_RUN_KIND, child.id)
    assert isinstance(claim, Claimed)
    db_session.commit()
    with pytest.raises(ValueError, match="definition or selection changed"):
        execute_property_index_run(run_id=child.id, lease=_Lease(), lease_token=claim.lease_token)
    assert COVERAGE_OPTION not in parent.execution_options


def test_deleted_target_is_satisfied_by_cascaded_binding_and_index_removal(
    db_session,
    session_factory,
    project,
    monkeypatch,
):
    from sqlalchemy import delete

    from backend.models.knowledge.entities import Entity
    from backend.models.tables.tabular_ontology import EntityTabularContribution

    parent, child, _, _ = _fixture(db_session, project, monkeypatch)
    entity = db_session.exec(select(Entity)).first()
    assert entity is not None
    entity_id = entity.id
    db_session.execute(delete(Entity).where(Entity.id == entity_id))
    db_session.commit()
    _execute(db_session, session_factory, monkeypatch, child)
    assert child.rows_processed == 2
    assert not db_session.exec(
        select(EntityTabularContribution).where(EntityTabularContribution.entity_id == entity_id)
    ).all()
    assert not db_session.exec(
        select(OntologyPropertyValue).where(OntologyPropertyValue.entity_id == entity_id)
    ).all()
    assert parent.execution_options[COVERAGE_OPTION]["entity_count"] == 2


def test_api_reports_current_replacement_and_offers_child_only_after_commit(
    admin_client,
    db_session,
    project,
    monkeypatch,
):
    import backend.modules.ontology.tabular_mapping.property_index_runs as runs

    parent, old, mapping, _ = _fixture(db_session, project, monkeypatch)
    old.status = "failed"
    db_session.add(old)
    db_session.commit()
    parent_offers, child_offers = [], []
    monkeypatch.setattr(
        run_kind, "dispatch_materialization_run", lambda **kw: parent_offers.append(kw)
    )
    monkeypatch.setattr(runs, "dispatch_property_index_run", lambda **kw: child_offers.append(kw))
    response = admin_client.post(
        f"/api/ontology/tabular/mappings/{mapping.id}/materialize", json={"force_rebuild": False}
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["id"] == str(parent.id) and payload["status"] == "completed"
    assert payload["property_index"]["status"] == "queued"
    assert payload["property_index"]["replaces_run_id"] == str(old.id)
    assert payload["property_index"]["telemetry"]["recovery"]["reason"] == "failed"
    assert not parent_offers and len(child_offers) == 1
    repeated = admin_client.post(
        f"/api/ontology/tabular/mappings/{mapping.id}/materialize", json={"force_rebuild": False}
    )
    assert repeated.status_code == 200, repeated.text
    assert repeated.json()["property_index"]["id"] == payload["property_index"]["id"]
    assert len(child_offers) == 1
