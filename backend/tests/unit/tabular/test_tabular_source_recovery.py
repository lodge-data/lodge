"""Tests for exact tabular source transaction recovery."""

from __future__ import annotations

from pytest import MonkeyPatch
from sqlmodel import Session, select

from backend.config import settings
from backend.core.tables.transactions import read_transaction_rows
from backend.models.events.domain_events import DomainEvent
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.models.tables.transactions import DataTableTransaction
from backend.modules.object_storage.factory import get_object_storage
from backend.modules.ontology.e2e_path_audit.projection import materialization_payload
from backend.modules.ontology.tabular_mapping.sources.health import datatable_source_health
from backend.modules.ontology.tabular_mapping.sources.health_constants import (
    SOURCE_HEALTH_METADATA_KEY,
)
from backend.modules.ontology.tabular_mapping.sources.recovery import (
    SOURCE_RECOVERY_METADATA_KEY,
    recover_project_tabular_sources,
)
from backend.tests.unit.tabular.tabular_source_recovery_helpers import (
    seed_unreadable_mapping_with_contributions,
)


def test_recovers_missing_source_transaction_from_exact_provenance(
    db_session: Session,
    project: Project,
    monkeypatch: MonkeyPatch,
    tmp_path,
) -> None:
    monkeypatch.setattr(settings, "object_storage_local_root", str(tmp_path))
    fixture = seed_unreadable_mapping_with_contributions(
        db_session,
        project,
        include_stale_run=True,
    )

    dry_run = recover_project_tabular_sources(
        db_session,
        project=project,
        actor_id=None,
        apply=False,
    )
    db_session.rollback()

    assert dry_run["recoverable_mappings"] == 1
    assert dry_run["recovered_mappings"] == 0

    result = recover_project_tabular_sources(
        db_session,
        project=project,
        actor_id=None,
        apply=True,
    )
    db_session.commit()

    datatable = db_session.get(DataTable, fixture["datatable_id"])
    mapping = db_session.get(TabularOntologyMapping, fixture["mapping_id"])
    assert datatable is not None
    assert mapping is not None
    assert result["recovered_mappings"] == 1
    assert result["recovered_rows"] == 2
    assert datatable.live_transaction_id != fixture["old_transaction_id"]
    assert datatable_source_health(db_session, datatable=datatable)["status"] == "readable"

    tx = db_session.get(DataTableTransaction, datatable.live_transaction_id)
    assert tx is not None
    assert get_object_storage().exists(tx.parquet_object_key)
    rows = read_transaction_rows(db_session, tx.id).to_dict(orient="records")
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
    assert mapping.mapping_config[SOURCE_RECOVERY_METADATA_KEY]["mode"] == (
        "ontology_provenance_snapshot"
    )
    assert mapping.mapping_config[SOURCE_RECOVERY_METADATA_KEY]["materialization_run_id"] == str(
        fixture["materialization_run_id"]
    )
    event = db_session.scalars(
        select(DomainEvent).where(
            DomainEvent.verb == "ontology.tabular.source.recovered",
            DomainEvent.asset_id == datatable.id,
        )
    ).one()
    assert event.payload["new_transaction_id"] == str(tx.id)


def test_repeated_recovery_preserves_original_source_transaction_proof(
    db_session: Session,
    project: Project,
    monkeypatch: MonkeyPatch,
    tmp_path,
) -> None:
    monkeypatch.setattr(settings, "object_storage_local_root", str(tmp_path))
    fixture = seed_unreadable_mapping_with_contributions(db_session, project)

    recover_project_tabular_sources(db_session, project=project, actor_id=None, apply=True)
    db_session.commit()
    datatable = db_session.get(DataTable, fixture["datatable_id"])
    mapping = db_session.get(TabularOntologyMapping, fixture["mapping_id"])
    assert datatable is not None
    assert mapping is not None
    first_recovered_transaction_id = datatable.live_transaction_id
    first_transaction = db_session.get(DataTableTransaction, first_recovered_transaction_id)
    assert first_transaction is not None
    recovery = dict(mapping.mapping_config[SOURCE_RECOVERY_METADATA_KEY])
    recovery["old_transaction_id"] = str(first_recovered_transaction_id)
    mapping.mapping_config = {**mapping.mapping_config, SOURCE_RECOVERY_METADATA_KEY: recovery}
    db_session.add(mapping)
    db_session.commit()
    get_object_storage().delete(first_transaction.parquet_object_key)
    assert datatable_source_health(db_session, datatable=datatable)["status"] == "unreadable"

    recover_project_tabular_sources(db_session, project=project, actor_id=None, apply=True)
    db_session.commit()
    db_session.refresh(datatable)
    db_session.refresh(mapping)

    recovery = mapping.mapping_config[SOURCE_RECOVERY_METADATA_KEY]
    assert recovery["old_transaction_id"] == str(fixture["old_transaction_id"])
    assert recovery["replaced_transaction_id"] == str(first_recovered_transaction_id)
    assert recovery["new_transaction_id"] == str(datatable.live_transaction_id)
    assert datatable.live_transaction_id != first_recovered_transaction_id
    assert datatable_source_health(db_session, datatable=datatable)["status"] == "readable"


def test_recovery_reactivates_mapping_deactivated_for_unreadable_source(
    db_session: Session,
    project: Project,
    monkeypatch: MonkeyPatch,
    tmp_path,
) -> None:
    monkeypatch.setattr(settings, "object_storage_local_root", str(tmp_path))
    fixture = seed_unreadable_mapping_with_contributions(db_session, project)
    mapping = db_session.get(TabularOntologyMapping, fixture["mapping_id"])
    assert mapping is not None
    mapping.status = "superseded"
    mapping.mapping_config = {
        **mapping.mapping_config,
        SOURCE_HEALTH_METADATA_KEY: {
            "status": "unreadable",
            "action": "deactivated_unreadable_source",
            "reason": "missing source snapshot",
        },
    }
    db_session.add(mapping)
    db_session.commit()

    result = recover_project_tabular_sources(
        db_session,
        project=project,
        actor_id=None,
        apply=True,
    )
    db_session.commit()
    db_session.refresh(mapping)

    assert result["recovered_mappings"] == 1
    assert result["details"][0]["mapping_reactivated"] is True
    assert mapping.status == "active"
    assert SOURCE_HEALTH_METADATA_KEY not in mapping.mapping_config
    assert SOURCE_RECOVERY_METADATA_KEY in mapping.mapping_config


def test_skips_provenance_recovery_when_columns_are_partial(
    db_session: Session,
    project: Project,
    monkeypatch: MonkeyPatch,
    tmp_path,
) -> None:
    monkeypatch.setattr(settings, "object_storage_local_root", str(tmp_path))
    seed_unreadable_mapping_with_contributions(
        db_session,
        project,
        source_rows=[{"external_id": "A"}, {"external_id": "B"}],
    )

    result = recover_project_tabular_sources(
        db_session,
        project=project,
        actor_id=None,
        apply=True,
    )
    db_session.commit()

    assert result["recoverable_mappings"] == 0
    assert result["recovered_mappings"] == 0
    assert "full provenance rows 0" in result["skipped"][0]["reason"]


def test_recovers_unmapped_source_columns_from_full_row_provenance(
    db_session: Session,
    project: Project,
    monkeypatch: MonkeyPatch,
    tmp_path,
) -> None:
    monkeypatch.setattr(settings, "object_storage_local_root", str(tmp_path))
    fixture = seed_unreadable_mapping_with_contributions(
        db_session,
        project,
        extra_columns=["unmapped_note"],
        source_rows=[
            {"external_id": "A", "name": "Alpha", "unmapped_note": "kept"},
            {"external_id": "B", "name": "Beta", "unmapped_note": "also kept"},
        ],
    )

    result = recover_project_tabular_sources(
        db_session,
        project=project,
        actor_id=None,
        apply=True,
    )
    db_session.commit()

    assert result["recovered_mappings"] == 1
    datatable = db_session.get(DataTable, fixture["datatable_id"])
    assert datatable is not None
    assert datatable.live_transaction_id != fixture["old_transaction_id"]
    rows = read_transaction_rows(db_session, datatable.live_transaction_id).to_dict(
        orient="records"
    )
    assert rows == [
        {
            "external_id": "A",
            "name": "Alpha",
            "unmapped_note": "kept",
            "__row_id": f"recovered:{fixture['mapping_id']}:0",
        },
        {
            "external_id": "B",
            "name": "Beta",
            "unmapped_note": "also kept",
            "__row_id": f"recovered:{fixture['mapping_id']}:1",
        },
    ]


def test_materialization_audit_reports_dry_run_source_recovery(
    db_session: Session,
    project: Project,
    monkeypatch: MonkeyPatch,
    tmp_path,
) -> None:
    monkeypatch.setattr(settings, "object_storage_local_root", str(tmp_path))
    fixture = seed_unreadable_mapping_with_contributions(db_session, project)

    payload = materialization_payload(db_session, project, limit=5)
    db_session.rollback()

    recovery = payload["source_recovery"]
    assert payload["source_health"]["unreadable_mappings"] == 1
    assert recovery["enabled"] is True
    assert recovery["active_problem_sources_scanned"] == 1
    assert recovery["recoverable_mappings"] == 1
    assert recovery["unrecoverable_mappings"] == 0
    assert recovery["recoverable_rows"] == 2
    assert recovery["details"][0]["mapping_id"] == str(fixture["mapping_id"])

    datatable = db_session.get(DataTable, fixture["datatable_id"])
    assert datatable is not None
    assert datatable.live_transaction_id == fixture["old_transaction_id"]
    assert datatable_source_health(db_session, datatable=datatable)["status"] == "unreadable"
