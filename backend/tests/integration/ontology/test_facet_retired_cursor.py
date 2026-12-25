"""Facet scans remain bounded and exact when many records have been retired."""

from decimal import Decimal
from uuid import UUID

import pytest
from sqlalchemy import event, text
from sqlmodel import col, select

from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ops.tasks.ontology.property_facet_summary_sweep import dirty_project_ids
from backend.models.knowledge.ontology_property_definitions import OntologyPropertyDefinition
from backend.models.knowledge.ontology_property_facet_summary import OntologyPropertyFacetSummary
from backend.models.knowledge.ontology_property_values import OntologyPropertyValue
from backend.modules.ontology.property_values import facet_summary
from backend.modules.ontology.property_values.facets import _property_value_scope
from backend.tests.api.ontology.test_ontology_entity_property_filters import _add_entity
from backend.tests.support.database_roles import owner_role

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def test_retired_rows_advance_the_cursor_without_sending_the_retired_set_per_chunk(
    db_session, project, monkeypatch
):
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
        entities = [
            _add_entity(db_session, project, name=f"Player {value}", properties={"score": value})
            for value in range(1, 7)
        ]
        retired = frozenset(entity.id for entity in entities[:3])
        scope, _ = _property_value_scope(
            db_session, project.id, operation=None, precomputed_retired_member_ids=retired
        )
        admitted = set(
            db_session.exec(
                select(OntologyPropertyValue.entity_id).where(
                    *scope.value_row_clauses(), col(OntologyPropertyValue.property_name) == "score"
                )
            ).all()
        )
        assert admitted == {entity.id for entity in entities[3:]}
        monkeypatch.setattr(facet_summary, "_resolve_retired_member_ids", lambda *_: retired)
        monkeypatch.setattr(facet_summary, "CHUNK_ROWS", 2)
        calls = []

        def capture(_conn, _cursor, statement, parameters, _context, _many):
            if "FROM ontology_property_values" in statement and statement.lstrip().startswith(
                "SELECT"
            ):
                calls.append(parameters)

        engine = db_session.get_bind()
        event.listen(engine, "before_cursor_execute", capture)
        try:
            for _ in range(5):
                report = facet_summary.refresh_project_facet_summary(
                    db_session, project.id, pacer=Unpaced(), max_chunks_per_property=1
                )
                if report.refreshed:
                    break
        finally:
            event.remove(engine, "before_cursor_execute", capture)
        assert report.refreshed == 1
        row = db_session.exec(
            select(OntologyPropertyFacetSummary).where(
                col(OntologyPropertyFacetSummary.project_id) == project.id,
                col(OntologyPropertyFacetSummary.property_name) == "score",
            )
        ).one()
        assert row.complete and row.count == 3
        assert (row.min_number, row.max_number) == (Decimal(4), Decimal(6))
        assert len(calls) >= 3
        for params in calls:
            values = params.values() if isinstance(params, dict) else params
            assert not any(
                isinstance(value, (tuple, list)) and set(value) == retired for value in values
            )


def test_numeric_cursor_round_trips_without_losing_precision():
    position = (Decimal("0.100000000000000000001"), UUID(int=1))
    encoded = facet_summary._cursor_to_text(position, "number")
    assert facet_summary._parse_cursor(encoded, "number") == position


def test_legacy_numeric_progress_is_rebuilt_before_publication():
    from types import SimpleNamespace

    row = SimpleNamespace(
        progress_cursor='{"key":"0.100000000000000000001","id":"00000000-0000-0000-0000-000000000001"}',
        staging_count=7,
        staging_min_number=Decimal("0.1"),
        staging_max_number=Decimal("0.1"),
        staging_min_date=None,
        staging_max_date=None,
        staging_top_values=None,
    )
    accumulator, cursor = facet_summary._resume_accumulator(row, "number")
    assert cursor is None and accumulator.count == 0


def test_high_precision_numbers_are_not_repeated_or_skipped_on_resume(
    db_session, project, monkeypatch
):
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
        numbers = [Decimal("0.100000000000000000001"), Decimal("0.100000000000000000002")]
        for index, value in enumerate(numbers):
            entity = _add_entity(
                db_session, project, name=f"Player {index}", properties={"score": index + 1}
            )
            db_session.execute(
                text(
                    "UPDATE ontology_property_values SET value_number=:value "
                    "WHERE entity_id=:entity AND property_name='score'"
                ),
                {"value": value, "entity": entity.id},
            )
        db_session.commit()
        monkeypatch.setattr(facet_summary, "CHUNK_ROWS", 1)
        for _ in range(4):
            report = facet_summary.refresh_project_facet_summary(
                db_session, project.id, pacer=Unpaced(), max_chunks_per_property=1
            )
            if report.refreshed:
                break
        assert report.refreshed == 1
        row = db_session.exec(
            select(OntologyPropertyFacetSummary).where(
                col(OntologyPropertyFacetSummary.project_id) == project.id,
                col(OntologyPropertyFacetSummary.property_name) == "score",
            )
        ).one()
        assert row.count == 2
        assert row.min_number == numbers[0] and row.max_number == numbers[1]


def test_legacy_complete_counts_are_not_served_and_are_scheduled_for_rebuild(db_session, project):
    with tenant_scope(project.tenant_id), owner_role(db_session):
        definition = OntologyPropertyDefinition(
            tenant_id=project.tenant_id, project_id=project.id, name="score", value_type="number"
        )
        db_session.add(definition)
        db_session.add(
            OntologyPropertyFacetSummary(
                project_id=project.id,
                tenant_id=project.tenant_id,
                property_name="score",
                value_type="number",
                policy_scope="sensitive",
                complete=True,
                dirty=False,
                count=99,
                algorithm_version=1,
            )
        )
        db_session.flush()
        result = facet_summary.read_cached_facets(
            db_session, project.id, selected=[definition], top_values_limit=10
        )
        assert result["filterable_properties"] == [
            {"key": "score", "value_type": "number", "pending": True}
        ]
        assert project.id in dirty_project_ids(db_session)


def test_draining_old_worker_cannot_publish_a_current_version(db_session, project):
    with tenant_scope(project.tenant_id), owner_role(db_session):
        row = OntologyPropertyFacetSummary(
            project_id=project.id,
            tenant_id=project.tenant_id,
            property_name="score",
            value_type="number",
            policy_scope="sensitive",
            complete=True,
            dirty=False,
            count=2,
            algorithm_version=2,
        )
        db_session.add(row)
        db_session.commit()
        db_session.execute(
            text("UPDATE ontology_property_facet_summary SET dirty=true WHERE id=:id"),
            {"id": row.id},
        )
        db_session.commit()
        db_session.refresh(row)
        assert row.algorithm_version == 2
        db_session.execute(
            text(
                "UPDATE ontology_property_facet_summary SET count=3, computed_at=now() WHERE id=:id"
            ),
            {"id": row.id},
        )
        db_session.commit()
        db_session.refresh(row)
        assert row.algorithm_version == 1
        assert project.id in dirty_project_ids(db_session)
