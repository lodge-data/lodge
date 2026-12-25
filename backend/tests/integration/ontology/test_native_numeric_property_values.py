"""Native numeric values survive real persistence and parser recertification."""

from dataclasses import replace
from decimal import Decimal

import pytest
from sqlalchemy import text
from sqlmodel import select

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_property_definitions import OntologyPropertyDefinition
from backend.models.knowledge.ontology_property_values import OntologyPropertyValue
from backend.models.tables.tabular_property_index import TabularOntologyPropertyIndexRun
from backend.modules.ontology.property_values import parsing
from backend.modules.ontology.property_values.entity_bulk import (
    sync_existing_entity_property_values,
)
from backend.modules.ontology.property_values.service import sync_entity_property_values
from backend.modules.ontology.tabular_mapping import property_index_coverage as coverage
from backend.modules.ontology.tabular_mapping.property_index_recovery import (
    POST_COMMIT_PROPERTY_INDEX_DISPATCHES,
)
from backend.tests.integration.ontology.test_property_index_full_coverage import _execute
from backend.tests.integration.ontology.test_property_index_recovery import _admit, _fixture

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("bulk", [False, True])
def test_native_numeric_storage_repair_and_physical_noop(db_session, project, bulk):
    properties = {"tiny": 1e-8, "bigint": 2**53 + 1, "huge": 1e20}
    entity = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="fixture",
        canonical_name="Numbers",
        properties=properties,
    )
    db_session.add(entity)
    for name in properties:
        db_session.add(
            OntologyPropertyDefinition(
                project_id=project.id, tenant_id=project.tenant_id, name=name, value_type="number"
            )
        )
    db_session.flush()

    def sync():
        if bulk:
            return sync_existing_entity_property_values(
                db_session,
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_ids=[entity.id],
            )
        return sync_entity_property_values(db_session, entity)

    assert sync() == 3
    db_session.flush()
    rows = db_session.exec(
        select(OntologyPropertyValue).where(OntologyPropertyValue.entity_id == entity.id)
    ).all()
    assert {row.property_name: row.value_number for row in rows} == {
        name: Decimal(str(value)) for name, value in properties.items()
    }
    tiny = next(row for row in rows if row.property_name == "tiny")
    tiny.value_number = 1
    db_session.add(tiny)
    db_session.flush()
    assert sync() == 1
    db_session.flush()
    db_session.refresh(tiny)
    assert tiny.value_number == Decimal("1E-8") and tiny.raw_text == "1e-08"
    statement = text(
        "SELECT id,ctid::text,updated_at FROM ontology_property_values "
        "WHERE entity_id=:entity_id ORDER BY id"
    )
    before = db_session.execute(statement, {"entity_id": entity.id}).all()
    assert sync() == 0
    db_session.flush()
    assert db_session.execute(statement, {"entity_id": entity.id}).all() == before


def test_parser_change_recertifies_completed_parent_and_repairs_native_values(
    db_session, session_factory, project, monkeypatch
):
    parent, old, mapping, table = _fixture(db_session, project, monkeypatch)
    db_session.add(
        OntologyPropertyDefinition(
            project_id=project.id, tenant_id=project.tenant_id, name="label", value_type="number"
        )
    )
    entities = db_session.exec(select(Entity)).all()
    for entity in entities:
        entity.properties = {"label": 1e-8}
        db_session.add(entity)
    old.status = "failed"
    db_session.add(old)
    db_session.commit()
    actual_parser = parsing.parse_property_value

    def legacy_parser(raw, **kwargs):
        parsed = actual_parser(raw, **kwargs)
        return replace(parsed, value_number=parsing._parse_number(parsed.raw_text.strip()))

    with monkeypatch.context() as previous:
        previous.setattr(
            coverage, "_parser_fingerprint", lambda: "legacy-native-number-text-extraction"
        )
        previous.setattr(
            "backend.modules.ontology.property_values.entity_bulk.parse_property_value",
            legacy_parser,
        )
        previous.setattr(
            "backend.modules.ontology.property_values.service.parse_property_value", legacy_parser
        )
        _admit(db_session, parent, mapping, table)
        child_id, _ = next(iter(db_session.info.pop(POST_COMMIT_PROPERTY_INDEX_DISPATCHES)))
        child = db_session.get(TabularOntologyPropertyIndexRun, child_id)
        _execute(db_session, session_factory, monkeypatch, child)
        legacy_certificate = parent.execution_options[coverage.COVERAGE_OPTION]["fingerprint"]
        legacy_values = db_session.exec(select(OntologyPropertyValue)).all()
        assert all(v.value_number == 1 for v in legacy_values), [
            (v.property_name, v.raw_text, v.value_number) for v in legacy_values
        ]
    _admit(db_session, parent, mapping, table)
    successor_id, _ = next(iter(db_session.info.pop(POST_COMMIT_PROPERTY_INDEX_DISPATCHES)))
    successor = db_session.get(TabularOntologyPropertyIndexRun, successor_id)
    assert successor.replaces_run_id == child.id and successor.rows_total == 2
    assert (
        successor.rows_processed == 0 and successor.scratch_generation != child.scratch_generation
    )
    _execute(db_session, session_factory, monkeypatch, successor)
    assert all(
        v.value_number == Decimal("1E-8")
        for v in db_session.exec(select(OntologyPropertyValue)).all()
    )
    assert parent.execution_options[coverage.COVERAGE_OPTION]["fingerprint"] != legacy_certificate
    _admit(db_session, parent, mapping, table)
    assert not db_session.info.get(POST_COMMIT_PROPERTY_INDEX_DISPATCHES)
