"""The actual index worker enforces recovery limits and commits progress atomically."""

from copy import deepcopy

import pytest
from sqlmodel import select

from backend.core.runtime import Claimed, claim_run, fail_run
from backend.models.knowledge.ontology_property_definitions import OntologyPropertyDefinition
from backend.models.knowledge.ontology_property_values import OntologyPropertyValue
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.projection.async_runs import enqueue_materialization_run
from backend.modules.ontology.projection.materialization_run_cancellation import (
    MaterializationRefreshPaused,
)
from backend.modules.ontology.tabular_mapping.property_index_coverage import COVERAGE_OPTION
from backend.modules.ontology.tabular_mapping.property_index_runs import PROPERTY_INDEX_RUN_KIND
from backend.tests.integration.ontology.test_property_index_recovery import _fixture
from backend.tests.unit.tabular.test_tabular_property_index_runs import _Lease
from backend.workers import tabular_property_index as worker

pytestmark = pytest.mark.integration


def seed(session, session_factory, project, monkeypatch, *, max_changes=2, max_entities=2):
    session.add(
        OntologyPropertyDefinition(
            project_id=project.id,
            tenant_id=project.tenant_id,
            name="label",
            value_type="text",
        )
    )
    session.commit()
    parent, child, mapping, table = _fixture(session, project, monkeypatch)
    parent.execution_options = {
        **parent.execution_options,
        "bounded_recovery": {
            "version": 1,
            "property_index": {"max_entities": max_entities, "max_changes": max_changes},
        },
    }
    session.add(parent)
    session.commit()
    monkeypatch.setattr("backend.workers.runtime.get_session", session_factory)
    monkeypatch.setattr(worker, "progress_session", session_factory)
    claim = claim_run(session, PROPERTY_INDEX_RUN_KIND, child.id)
    assert isinstance(claim, Claimed)
    session.commit()
    return parent, child, claim


def test_real_worker_uses_bounded_writer_and_publishes_coverage(
    db_session, session_factory, project, monkeypatch
):
    parent, child, claim = seed(db_session, session_factory, project, monkeypatch)

    def forbidden(*args, **kwargs):
        raise AssertionError("Recovery must not use the unrestricted indexing lane")

    monkeypatch.setattr(
        "backend.modules.ontology.tabular_mapping.materialization.postprocessing.index_materialized_entity_properties",
        forbidden,
    )
    worker.execute_property_index_run(
        run_id=child.id, lease=_Lease(), lease_token=claim.lease_token
    )
    db_session.expire_all()
    assert child.status == "completed" and child.rows_processed == 2
    assert len(db_session.exec(select(OntologyPropertyValue)).all()) == 2
    progress = parent.execution_options["bounded_recovery"]["property_index"]["progress"]
    assert progress["rows"] == progress["changes"] == 2
    assert progress["cursor"] == str(child.cursor_entity_id)
    assert parent.execution_options[COVERAGE_OPTION]["child_run_id"] == str(child.id)
    # Only the real worker's successful coverage and dependency-release commit
    # may release automatic admission. A parent marked completed is insufficient.
    saved = deepcopy(parent.execution_options)
    for damage in ("certificate", "dependency", "generation", "count", "current", "status"):
        parent.execution_options = deepcopy(saved)
        if damage == "certificate":
            parent.execution_options.pop(COVERAGE_OPTION)
        elif damage == "dependency":
            parent.execution_options["graph_refresh_after_property_index"]["state"] = "waiting"
        elif damage == "generation":
            parent.execution_options[COVERAGE_OPTION]["generation"] = "stale"
        elif damage == "count":
            parent.execution_options[COVERAGE_OPTION]["entity_count"] = 1
        elif damage == "current":
            child.is_current = False
        else:
            child.status = "failed"
        db_session.add_all([parent, child])
        db_session.commit()
        with pytest.raises(MaterializationRefreshPaused):
            _automatic_admission(db_session, parent)
        db_session.rollback()
        child.is_current = True
        child.status = "completed"
    parent.execution_options = saved
    db_session.add_all([parent, child])
    db_session.commit()
    # A subsequent configuration change must not hold an already finished
    # recovery forever. The next run is allowed to materialize new inputs.
    mapping = db_session.get(TabularOntologyMapping, parent.mapping_id)
    mapping.mapping_config = {**mapping.mapping_config, "name_template": "New name"}
    db_session.add(mapping)
    db_session.commit()
    successor = _automatic_admission(db_session, parent)
    assert successor.id != parent.id and successor.status == "queued"


def _automatic_admission(session, parent, trigger="scheduled"):
    return enqueue_materialization_run(
        session,
        mapping=session.get(TabularOntologyMapping, parent.mapping_id),
        datatable=session.get(DataTable, parent.datatable_id),
        tenant_id=parent.tenant_id,
        actor_id=None,
        trigger_kind=trigger,
        force_rebuild=True,
    )


@pytest.mark.parametrize("status", ["queued", "running", "failed", "cancelled", "completed"])
@pytest.mark.parametrize("trigger", ["scheduled", "asset_graph"])
def test_parent_success_does_not_release_unfinished_recovery_index(
    db_session, session_factory, project, monkeypatch, status, trigger
):
    parent, child, _ = seed(db_session, session_factory, project, monkeypatch)
    assert parent.status == "completed"
    child.status = status
    db_session.add(child)
    db_session.commit()
    with pytest.raises(MaterializationRefreshPaused):
        _automatic_admission(db_session, parent, trigger)


@pytest.mark.parametrize("limit", ["max_entities", "max_changes"])
def test_real_worker_stops_before_over_budget_writes(
    db_session, session_factory, project, monkeypatch, limit
):
    parent, child, claim = seed(db_session, session_factory, project, monkeypatch, **{limit: 1})
    with pytest.raises(ValueError, match="budget"):
        worker.execute_property_index_run(
            run_id=child.id, lease=_Lease(), lease_token=claim.lease_token
        )
    db_session.expire_all()
    assert db_session.exec(select(OntologyPropertyValue)).all() == []
    assert child.rows_processed == 0
    assert COVERAGE_OPTION not in parent.execution_options


def test_interruption_after_page_commit_retains_budget_and_cursor(
    db_session, session_factory, project, monkeypatch
):
    parent, child, claim = seed(db_session, session_factory, project, monkeypatch)
    # Interrupt the observation after the data commit, before the old worker
    # would have persisted its page cursor in the independent progress session.
    from backend.modules.ontology.tabular_mapping import property_index_runs

    original = property_index_runs.record_property_index_progress

    def interrupted(**kwargs):
        raise RuntimeError("worker interrupted after page commit")

    monkeypatch.setattr(property_index_runs, "record_property_index_progress", interrupted)
    with pytest.raises(RuntimeError, match="after page commit"):
        worker.execute_property_index_run(
            run_id=child.id, lease=_Lease(), lease_token=claim.lease_token
        )
    db_session.expire_all()
    assert child.rows_processed == 2 and child.cursor_entity_id is not None
    assert (
        parent.execution_options["bounded_recovery"]["property_index"]["progress"]["changes"] == 2
    )

    assert COVERAGE_OPTION not in parent.execution_options
    monkeypatch.setattr(property_index_runs, "record_property_index_progress", original)
    worker.execute_property_index_run(
        run_id=child.id, lease=_Lease(), lease_token=claim.lease_token
    )
    db_session.expire_all()
    assert child.status == "completed"
    assert (
        parent.execution_options["bounded_recovery"]["property_index"]["progress"]["changes"] == 2
    )


@pytest.mark.parametrize("replace_child", [False, True])
def test_whole_job_budget_survives_committed_pages(
    db_session, session_factory, project, monkeypatch, replace_child
):
    from backend.modules.ontology.tabular_mapping import property_index_runs

    parent, child, claim = seed(db_session, session_factory, project, monkeypatch, max_changes=1)
    original = property_index_runs.property_index_entity_page

    def one_at_a_time(session, run):
        page = original(session, run)
        return property_index_runs.PropertyIndexPage(page.entity_ids[:1], set())

    monkeypatch.setattr(property_index_runs, "property_index_entity_page", one_at_a_time)
    for attempt in range(2):
        with pytest.raises(ValueError, match="write budget"):
            worker.execute_property_index_run(
                run_id=child.id, lease=_Lease(), lease_token=claim.lease_token
            )
        db_session.expire_all()
        assert child.rows_processed == 1
        assert len(db_session.exec(select(OntologyPropertyValue)).all()) == 1
        progress = parent.execution_options["bounded_recovery"]["property_index"]["progress"]
        assert progress["rows"] == progress["changes"] == 1
        assert COVERAGE_OPTION not in parent.execution_options
        if replace_child and attempt == 0:
            from backend.models.tables.tabular_property_index import TabularOntologyPropertyIndexRun
            from backend.modules.ontology.tabular_mapping.property_index_recovery import (
                recover_completed_property_index,
            )

            fail_run(
                db_session,
                PROPERTY_INDEX_RUN_KIND,
                child.id,
                lease_token=claim.lease_token,
                error="write budget exceeded",
            )
            db_session.commit()
            prior = child
            recover_completed_property_index(db_session, parent=parent, actor_id=None)
            db_session.commit()
            child = db_session.exec(
                select(TabularOntologyPropertyIndexRun).where(
                    TabularOntologyPropertyIndexRun.replaces_run_id == prior.id,
                )
            ).one()
            assert child.rows_processed == 1
            assert child.cursor_entity_id == prior.cursor_entity_id
            assert prior.status == "failed" and not prior.is_current
            claim = claim_run(db_session, PROPERTY_INDEX_RUN_KIND, child.id)
            assert isinstance(claim, Claimed)
            db_session.commit()


def test_bounded_worker_refuses_missing_budget(db_session, session_factory, project, monkeypatch):
    parent, child, claim = seed(db_session, session_factory, project, monkeypatch)
    parent.execution_options = {**parent.execution_options, "bounded_recovery": {"version": 1}}
    db_session.add(parent)
    db_session.commit()
    with pytest.raises(ValueError, match="explicit whole-index budget"):
        worker.execute_property_index_run(
            run_id=child.id, lease=_Lease(), lease_token=claim.lease_token
        )
    db_session.expire_all()
    assert db_session.exec(select(OntologyPropertyValue)).all() == []
    assert COVERAGE_OPTION not in parent.execution_options


def test_real_worker_repairs_existing_index_on_merged_main(
    db_session, session_factory, project, monkeypatch
):
    from sqlalchemy import text

    from backend.models.tables.tabular_materialization_scratch import (
        TabularMaterializationRunEntity,
    )
    from backend.tests.integration.branches.test_main_compaction_triggers import _branch, _join_main

    parent, child, claim = seed(db_session, session_factory, project, monkeypatch)
    ids = list(
        db_session.exec(
            select(TabularMaterializationRunEntity.entity_id).where(
                TabularMaterializationRunEntity.run_id == parent.id
            )
        ).all()
    )
    branch = _branch(db_session, project)
    from backend.core.ontology.branch_scope import selected_branch_scope

    with selected_branch_scope(branch.id):
        for entity_id in ids:
            db_session.add(
                OntologyPropertyValue(
                    project_id=project.id,
                    tenant_id=project.tenant_id,
                    project_branch_id=branch.id,
                    entity_id=entity_id,
                    target_kind="entity",
                    property_name="label",
                    value_type="text",
                    raw_text="outdated",
                    value_text="outdated",
                    parse_status="parsed",
                )
            )
            db_session.execute(
                text("UPDATE entities SET project_branch_id=:branch WHERE id=:id"),
                {"branch": branch.id, "id": entity_id},
            )
        db_session.commit()
    _join_main(db_session, project, branch)
    worker.execute_property_index_run(
        run_id=child.id, lease=_Lease(), lease_token=claim.lease_token
    )
    db_session.expire_all()
    assert child.status == "completed" and child.rows_processed == 2
    progress = parent.execution_options["bounded_recovery"]["property_index"]["progress"]
    assert progress["changes"] == 2
    assert parent.execution_options[COVERAGE_OPTION]["child_run_id"] == str(child.id)
    assert all(
        row.raw_text != "outdated" for row in db_session.exec(select(OntologyPropertyValue)).all()
    )
