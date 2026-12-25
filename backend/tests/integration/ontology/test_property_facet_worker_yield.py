"""A yielded facet worker resumes its committed cursor without publishing partial data."""

from contextlib import contextmanager

import pytest
from sqlmodel import col, select

from backend.core.middleware.tenant_context import tenant_scope
from backend.models.knowledge.ontology_property_definitions import OntologyPropertyDefinition
from backend.models.knowledge.ontology_property_facet_summary import OntologyPropertyFacetSummary
from backend.modules.ontology.property_values import facet_summary
from backend.tests.api.ontology.test_ontology_entity_property_filters import _add_entity
from backend.workers import property_facet_summary as worker

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def test_worker_yield_replays_uncommitted_chunk_and_publishes_complete_result(
    db_session, project, monkeypatch
):
    class Pacer:
        def after_batch(self, ios, checkpoint):
            checkpoint()

    @contextmanager
    def session():
        yield db_session

    with tenant_scope(project.tenant_id):
        db_session.add(
            OntologyPropertyDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name="score",
                value_type="number",
            )
        )
        db_session.commit()
        for value in range(1, 13):
            _add_entity(db_session, project, name=f"Player {value}", properties={"score": value})

        monkeypatch.setattr(facet_summary, "CHUNK_ROWS", 3)
        monkeypatch.setattr(facet_summary, "_default_pacer", Pacer)
        monkeypatch.setattr(worker, "_facet_session", session)
        sent = []
        monkeypatch.setattr(
            worker.refresh_property_facet_summary_actor,
            "send_with_options",
            lambda **options: sent.append(options),
        )
        times = iter([0, worker.PASS_SECONDS])
        monkeypatch.setattr(worker, "monotonic", lambda: next(times))

        worker.refresh_property_facet_summary_actor.fn(str(project.id))
        db_session.expire_all()
        row = db_session.exec(
            select(OntologyPropertyFacetSummary).where(
                col(OntologyPropertyFacetSummary.project_id) == project.id,
                col(OntologyPropertyFacetSummary.property_name) == "score",
            )
        ).one()
        assert not row.complete
        assert row.progress_cursor is not None
        assert row.staging_count == 3
        assert len(sent) == 1

        monkeypatch.setattr(worker, "monotonic", lambda: 0)
        worker.refresh_property_facet_summary_actor.fn(str(project.id))
        db_session.expire_all()
        row = db_session.exec(
            select(OntologyPropertyFacetSummary).where(
                col(OntologyPropertyFacetSummary.project_id) == project.id,
                col(OntologyPropertyFacetSummary.property_name) == "score",
            )
        ).one()
        assert row.complete and not row.dirty
        assert row.count == 12
        assert float(row.min_number) == 1
        assert float(row.max_number) == 12
        assert row.progress_cursor is None
        assert len(sent) == 1
