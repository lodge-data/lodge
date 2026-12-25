"""Existing-entity pages commit bounded prefixes without changing typed output."""

import pytest
from sqlmodel import select

from backend.core.runtime import Claimed, claim_run
from backend.models.knowledge.ontology_property_values import OntologyPropertyValue
from backend.modules.ontology.tabular_mapping import property_index_runs as runs
from backend.tests.unit.tabular.test_tabular_property_index_runs import (
    _PROPS,
    _definitions,
    _graph_run,
    _Lease,
)
from backend.workers.tabular_property_index import execute_property_index_run

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("existing_count", [0, 501, 1001])
def test_candidate_preserves_new_fast_lane_and_ordered_existing_prefix(
    db_session, project, existing_count
):
    parent, entities = _graph_run(
        db_session, project, entity_count=1001, existing_count=existing_count
    )
    child = runs.schedule_property_index_run(db_session, materialization_run=parent)
    db_session.commit()
    seen = []
    while page := runs.property_index_entity_page(db_session, child):
        if not page.entity_ids:
            break
        if not seen and existing_count == 0:
            assert len(page.entity_ids) == 1001
        assert len(page.entity_ids) <= (10000 if existing_count == 0 else 500)
        assert page.new_entity_ids <= set(page.entity_ids)
        seen.extend(page.entity_ids)
        child.cursor_entity_id = page.entity_ids[-1]
        child.rows_processed = len(seen)
    assert seen == sorted(entity.id for entity in entities)


def test_real_worker_commits_existing_prefix_before_interruption_and_resumes(
    db_session, session_factory, project, monkeypatch
):
    _definitions(db_session, project)
    parent, entities = _graph_run(
        db_session, project, entity_count=501, existing_count=501, properties=_PROPS
    )
    child = runs.schedule_property_index_run(db_session, materialization_run=parent)
    db_session.commit()
    claim = claim_run(db_session, runs.PROPERTY_INDEX_RUN_KIND, child.id)
    assert isinstance(claim, Claimed)
    db_session.commit()
    monkeypatch.setattr("backend.workers.runtime.get_session", session_factory)
    monkeypatch.setattr("backend.workers.tabular_property_index.progress_session", session_factory)
    original = runs.property_index_entity_page

    def fail_second(session, run):
        if run.rows_processed == 500:
            raise RuntimeError("interrupted after bounded commit")
        return original(session, run)

    monkeypatch.setattr(runs, "property_index_entity_page", fail_second)
    with pytest.raises(RuntimeError, match="bounded commit"):
        execute_property_index_run(run_id=child.id, lease=_Lease(), lease_token=claim.lease_token)
    db_session.expire_all()
    assert child.rows_processed == 500
    before = list(db_session.exec(select(OntologyPropertyValue)).all())
    assert len({value.entity_id for value in before}) == 500
    saved = {value.id: value.updated_at for value in before}
    monkeypatch.setattr(runs, "property_index_entity_page", original)
    execute_property_index_run(run_id=child.id, lease=_Lease(), lease_token=claim.lease_token)
    db_session.expire_all()
    assert child.status == "completed" and child.rows_processed == 501
    after = list(db_session.exec(select(OntologyPropertyValue)).all())
    assert {value.entity_id for value in after} == {entity.id for entity in entities}
    assert {value.id: value.updated_at for value in after if value.id in saved} == saved
