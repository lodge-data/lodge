"""Recreate a retired mapping without duplicating or abandoning its source entities."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

import backend.modules.ontology.tabular_mapping.materialization.rows as row_loop
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.projects.projects import Project
from backend.modules.ontology.tabular_mapping.retirement import retire_tabular_mapping
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import (
    _columns,
    _datatable,
    _entities,
    _patch_rows,
    _proposal,
    _seed_ontology,
    approve_tabular_ontology_proposal,
    materialize_tabular_ontology_mapping,
    schema_fingerprint,
)


@pytest.mark.parametrize("ledger_mode", ["compact", "bundled", "bundled-unprepared"])
@pytest.mark.parametrize("restored_value", ["original", None, ""])
def test_recreated_retired_mapping_restores_values_on_the_same_entities(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    admin_client: TestClient,
    ledger_mode: str,
    restored_value: str | None,
) -> None:
    monkeypatch.setenv("LODGE_TABULAR_RELATIONSHIP_LEDGER_MODE", ledger_mode.split("-")[0])
    compiled_calls = []
    compile_row = row_loop.compile_new_bundled_row

    def tracked_compile(**kwargs):
        compiled_calls.append(kwargs["row_index"])
        if ledger_mode == "bundled-unprepared":
            kwargs["prepared"] = None
        return compile_row(**kwargs)

    monkeypatch.setattr(row_loop, "compile_new_bundled_row", tracked_compile)
    _seed_ontology(
        db_session, tenant_id=project.tenant_id, project_id=project.id, entity_types=["recruit"]
    )
    table = _datatable(
        db_session,
        project,
        name="Scores",
        columns=_columns("id", "name", "score", "category"),
        pk_columns=["id"],
        row_count=1,
    )
    config = {
        "entity_type": "recruit",
        "display_name": "Scores",
        "identity_columns": ["id"],
        "name_column": "name",
        "property_mappings": [
            {"property": "score", "column": "score", "type": "string"},
            {"property": "category", "column": "category", "type": "string"},
        ],
        "property_provenance_mode": "row",
        "relationship_mappings": [],
        "schema_fingerprint": schema_fingerprint(table),
    }
    original = approve_tabular_ontology_proposal(
        db_session,
        proposal=_proposal(db_session, table, config),
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    _patch_rows(
        monkeypatch,
        {table.id: [{"id": "1", "name": "John", "score": "changed", "category": "generated"}]},
    )
    materialize_tabular_ontology_mapping(
        db_session,
        mapping=original,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    [before] = _entities(db_session, project)
    _declare_review_note(db_session, project, "recruit")
    review = admin_client.patch(
        f"/api/ontology/entities/{before.id}/profile",
        json={
            "properties": {"review_note": "Keep this review", "category": "Human corrected"},
            "corrects": ["category"],
        },
    )
    assert review.status_code == 200, review.text
    retire_tabular_mapping(
        db_session,
        mapping=original,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
        confirm_mapping_name=original.name,
    )
    replacement = approve_tabular_ontology_proposal(
        db_session,
        proposal=_proposal(db_session, table, config),
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    assert replacement.id != original.id and original.status == "retired"
    _patch_rows(
        monkeypatch,
        {table.id: [{"id": "1", "name": "John", "score": restored_value, "category": None}]},
    )
    run = materialize_tabular_ontology_mapping(
        db_session,
        mapping=replacement,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    assert run.status == "completed"
    [after] = _entities(db_session, project)
    assert after.id == before.id
    assert after.properties["score"] == (restored_value or None)
    profile = admin_client.get(f"/api/ontology/entities/{after.id}")
    assert profile.status_code == 200, profile.text
    assert profile.json()["properties"]["review_note"] == "Keep this review"
    assert profile.json()["properties"]["category"] == "Human corrected"
    assert after.source_mapping_id == replacement.id
    assert bool(compiled_calls) == ledger_mode.startswith("bundled")

    # A later source refresh on the same mapping must clear the generated
    # value too, without relying on replacement-mapping ownership changes.
    _patch_rows(
        monkeypatch,
        {table.id: [{"id": "1", "name": "John", "score": None, "category": None}]},
    )
    rerun = materialize_tabular_ontology_mapping(
        db_session,
        mapping=replacement,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    assert rerun.status == "completed"
    [refreshed] = _entities(db_session, project)
    assert refreshed.id == before.id
    assert refreshed.properties["score"] is None
    assert refreshed.properties["category"] == "Human corrected"


def _declare_review_note(session: Session, project: Project, entity_type: str) -> None:
    """The reviewer's own field is declared on the type, as every new property must be."""

    row = session.exec(
        select(EntityTypeDefinition)
        .where(EntityTypeDefinition.project_id == project.id)
        .where(EntityTypeDefinition.name == entity_type)
    ).one()
    row.properties = [
        *(row.properties or []),
        {"name": "review_note", "type": "string", "temporal": False},
    ]
    session.add(row)
    session.commit()
