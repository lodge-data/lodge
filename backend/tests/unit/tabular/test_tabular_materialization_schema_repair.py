"""Tests for compatible schema repair during tabular materialization refresh."""

from __future__ import annotations

import pytest
from sqlmodel import Session

from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.projects.projects import Project
from backend.modules.ontology.tabular_mapping.common import schema_fingerprint
from backend.modules.ontology.tabular_mapping.materialization.freshness import (
    refresh_stale_tabular_materializations,
)
from backend.modules.ontology.tabular_mapping.materialization.schema_repair import (
    refresh_compatible_schema_fingerprint,
)
from backend.tests.unit.tabular.test_tabular_materialization_freshness import _seed_stale_mapping

pytestmark = pytest.mark.unit


def test_column_evidence_does_not_repin_an_approved_mapping(
    db_session: Session, project: Project
) -> None:
    fixture = _seed_stale_mapping(db_session, project, name="Trial")
    mapping, table = fixture["mapping"], fixture["datatable"]
    mapping.schema_fingerprint = schema_fingerprint(table)
    mapping.mapping_config = {
        **mapping.mapping_config,
        "schema_fingerprint": mapping.schema_fingerprint,
    }
    db_session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="trial",
            display_name="Trial",
            properties=[],
        )
    )
    db_session.add(mapping)
    db_session.commit()
    db_session.refresh(mapping)
    approved_snapshot = mapping.model_dump(mode="json")
    evidence = [{"table_id": str(table.id), "column": "source_id"}]
    table.columns = [{**table.columns[0], "source_columns": evidence}]
    db_session.add(table)
    db_session.commit()

    repair = refresh_compatible_schema_fingerprint(
        db_session, mapping=mapping, datatable=table, tenant_id=project.tenant_id
    )
    db_session.commit()
    db_session.refresh(mapping)

    assert repair is None
    assert mapping.model_dump(mode="json") == approved_snapshot
    assert table.columns[0]["source_columns"] == evidence


@pytest.mark.parametrize("change", ["name", "type", "pk", "override", "extra_column"])
def test_real_schema_changes_still_change_the_mapping_pin(
    db_session: Session, project: Project, change: str
) -> None:
    table = _seed_stale_mapping(db_session, project, name="Trial")["datatable"]
    before = schema_fingerprint(table)
    if change in {"name", "type"}:
        table.columns = [{**table.columns[0], change: "changed"}]
    elif change == "pk":
        table.pk_columns = ["id"]
    elif change == "override":
        table.schema_overrides = {"id": "BIGINT"}
    else:
        table.columns = [*table.columns, {"name": "new_column", "type": "TEXT"}]
    assert schema_fingerprint(table) != before


def test_refresh_updates_compatible_stale_schema_fingerprint(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fixture = _seed_stale_mapping(db_session, project, name="Trial")
    mapping = fixture["mapping"]
    datatable = fixture["datatable"]
    old_fingerprint = mapping.schema_fingerprint
    fixture["run"].status = "failed"
    fixture["run"].failed_row_count = 1
    fixture["run"].failures = [
        {
            "error": (
                "Mapping was built for a different DataTable schema. Refresh the profile "
                "and approve a current mapping before materialization."
            )
        }
    ]
    db_session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="trial",
            display_name="Trial",
            properties=[],
        )
    )
    db_session.add(fixture["run"])
    db_session.commit()
    monkeypatch.setattr(
        "backend.workers.tabular_materialization.enqueue_tabular_materialization_run",
        lambda _run_id: None,
    )

    result = refresh_stale_tabular_materializations(
        db_session,
        project=project,
        actor_id=None,
    )
    db_session.refresh(mapping)

    assert result["status"] == "queued"
    assert result["mappings"][0]["schema_repair"] == {
        "previous_schema_fingerprint": old_fingerprint,
        "schema_fingerprint": schema_fingerprint(datatable),
        "mode": "compatible_columns",
    }
    assert mapping.schema_fingerprint == schema_fingerprint(datatable)
    assert mapping.mapping_config["schema_fingerprint"] == schema_fingerprint(datatable)
    assert result["after"]["not_terminal_mappings"] == 1
