"""A timed-out facet resumes with a smaller chunk and preserves exact counts."""

import pytest
from sqlalchemy.exc import OperationalError
from sqlmodel import col, select

from backend.core.middleware.tenant_context import tenant_scope
from backend.models.knowledge.ontology_property_definitions import OntologyPropertyDefinition
from backend.models.knowledge.ontology_property_facet_summary import OntologyPropertyFacetSummary
from backend.modules.ontology.property_values import facet_summary
from backend.tests.api.ontology.test_ontology_entity_property_filters import _add_entity

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def test_timeout_retry_resumes_at_a_chunk_the_database_can_finish(db_session, project, monkeypatch):
    class Unpaced:
        def after_batch(self, ios, checkpoint):
            checkpoint()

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
        sizes = []
        real_chunk = facet_summary._run_chunk

        def limited_chunk(*args, **kwargs):
            size = args[-1]
            sizes.append(size)
            if size > 50:
                raise OperationalError("facet", {}, Exception("statement timeout"))
            return real_chunk(*args, **kwargs)

        monkeypatch.setattr(facet_summary, "_run_chunk", limited_chunk)
        first = facet_summary.refresh_project_facet_summary(db_session, project.id, pacer=Unpaced())
        assert first.in_progress == 1
        second = facet_summary.refresh_project_facet_summary(
            db_session, project.id, pacer=Unpaced()
        )
        assert second.refreshed == 1 and second.in_progress == 0
        row = db_session.exec(
            select(OntologyPropertyFacetSummary).where(
                col(OntologyPropertyFacetSummary.project_id) == project.id,
                col(OntologyPropertyFacetSummary.property_name) == "score",
            )
        ).one()
        assert row.complete and not row.dirty and row.count == 12
        assert (float(row.min_number), float(row.max_number)) == (1, 12)
        assert sizes == [5000, 1250, 500, 50]


def test_a_timeout_size_is_not_retried_after_each_success(db_session, project, monkeypatch):
    from uuid import UUID

    class Unpaced:
        def after_batch(self, ios, checkpoint):
            checkpoint()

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
        monkeypatch.setattr(facet_summary, "CHUNK_ROWS", 80)
        sizes = []

        def simulated_chunk(
            _session, _scope, _project, _tenant, _name, _kind, cursor, size, **_kwargs
        ):
            sizes.append(size)
            if size > 50:
                raise OperationalError("facet", {}, Exception("statement timeout"))
            start = int(cursor[0]) if cursor else 0
            values = list(range(start + 1, min(120, start + size) + 1))
            next_cursor = (values[-1], UUID(int=values[-1])) if values else cursor
            return values, next_cursor, len(values) < size, 1

        monkeypatch.setattr(facet_summary, "_run_chunk", simulated_chunk)
        assert (
            facet_summary.refresh_project_facet_summary(
                db_session, project.id, pacer=Unpaced()
            ).in_progress
            == 1
        )
        result = facet_summary.refresh_project_facet_summary(
            db_session, project.id, pacer=Unpaced()
        )
        assert result.refreshed == 1 and result.in_progress == 0
        row = db_session.exec(
            select(OntologyPropertyFacetSummary).where(
                col(OntologyPropertyFacetSummary.project_id) == project.id,
                col(OntologyPropertyFacetSummary.property_name) == "score",
            )
        ).one()
        assert row.count == 120 and (float(row.min_number), float(row.max_number)) == (1, 120)
        assert sizes == [80, 50, 80, 50, 50]


@pytest.mark.parametrize(
    ("cursor", "staged", "generation"),
    [("cursor", None, None), (None, 0, None), (None, None, 0)],
)
def test_incomplete_or_interrupted_rows_restart_small(cursor, staged, generation):
    from types import SimpleNamespace

    from backend.modules.ontology.property_values.facet_chunk_sizing import initial_chunk_rows

    row = SimpleNamespace(
        progress_cursor=cursor, staging_count=staged, accumulating_generation=generation
    )
    assert initial_chunk_rows(row, 5000) == 50
    assert initial_chunk_rows(row, 3) == 3
    assert initial_chunk_rows(None, 5000) == 5000
