"""Tests for provenance row deduplication during tabular source recovery."""

from __future__ import annotations

from pytest import MonkeyPatch
from sqlmodel import Session

from backend.config import settings
from backend.core.tables.transactions import read_transaction_rows
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import EntityTabularContribution
from backend.modules.ontology.tabular_mapping.sources.recovery import (
    recover_project_tabular_sources,
)
from backend.tests.unit.tabular.tabular_source_recovery_helpers import (
    seed_unreadable_mapping_with_contributions,
)


def test_recovers_source_rows_with_multiple_projection_contributions(
    db_session: Session,
    project: Project,
    monkeypatch: MonkeyPatch,
    tmp_path,
) -> None:
    monkeypatch.setattr(settings, "object_storage_local_root", str(tmp_path))
    fixture = seed_unreadable_mapping_with_contributions(db_session, project)
    for index, source_columns in enumerate(
        [
            {"external_id": "A", "name": "Alpha"},
            {"external_id": "B", "name": "Beta"},
        ]
    ):
        db_session.add(
            EntityTabularContribution(
                tenant_id=project.tenant_id,
                project_id=project.id,
                datatable_id=fixture["datatable_id"],
                mapping_id=fixture["mapping_id"],
                materialization_run_id=fixture["materialization_run_id"],
                source_transaction_id=fixture["old_transaction_id"],
                row_key=f"row-{index}",
                source_columns=source_columns,
                identity_values={"external_id": source_columns["external_id"]},
                relationship_key=f"relationship-{index}",
            )
        )
    db_session.commit()

    result = recover_project_tabular_sources(
        db_session,
        project=project,
        actor_id=None,
        apply=True,
    )
    db_session.commit()

    assert result["recovered_mappings"] == 1
    assert result["recovered_rows"] == 2
    datatable = db_session.get(DataTable, fixture["datatable_id"])
    assert datatable is not None
    rows = read_transaction_rows(db_session, datatable.live_transaction_id).to_dict(
        orient="records"
    )
    assert rows == [
        {
            "external_id": "A",
            "name": "Alpha",
            "__row_id": f"recovered:{fixture['mapping_id']}:0",
        },
        {
            "external_id": "B",
            "name": "Beta",
            "__row_id": f"recovered:{fixture['mapping_id']}:1",
        },
    ]


def test_skips_recovery_when_distinct_source_rows_do_not_match_table_row_count(
    db_session: Session,
    project: Project,
    monkeypatch: MonkeyPatch,
    tmp_path,
) -> None:
    monkeypatch.setattr(settings, "object_storage_local_root", str(tmp_path))
    fixture = seed_unreadable_mapping_with_contributions(db_session, project)
    db_session.add(
        EntityTabularContribution(
            tenant_id=project.tenant_id,
            project_id=project.id,
            datatable_id=fixture["datatable_id"],
            mapping_id=fixture["mapping_id"],
            materialization_run_id=fixture["materialization_run_id"],
            source_transaction_id=fixture["old_transaction_id"],
            row_key="row-0",
            source_columns={"external_id": "A", "name": "Conflicting Alpha"},
            identity_values={"external_id": "A"},
        )
    )
    db_session.commit()

    result = recover_project_tabular_sources(
        db_session,
        project=project,
        actor_id=None,
        apply=True,
    )
    db_session.commit()

    assert result["recoverable_mappings"] == 0
    assert result["recovered_mappings"] == 0
    assert "full provenance rows 3 do not match DataTable row_count 2" in result["skipped"][0][
        "reason"
    ]
