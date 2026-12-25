"""Real-Postgres coverage for bounded explicit property provenance."""

from __future__ import annotations

from datetime import UTC, date, datetime, timezone
from typing import Any

import pytest
from sqlalchemy import func, text
from sqlmodel import Session, col, select

import backend.modules.ontology.tabular_mapping.materialization.batching as materialization_batching
import backend.modules.ontology.tabular_mapping.materialization.core as materialization_core
import backend.modules.ontology.tabular_mapping.materialization.scale_policy as scale_policy
from backend.core.ontology.provenance.properties import value_fingerprint
from backend.models.knowledge.ontology_property_provenance import OntologyPropertyProvenance
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import EntityTabularContribution
from backend.models.tables.transactions import DataTableTransaction
from backend.modules.ontology.tabular_mapping import materialize_tabular_ontology_mapping
from backend.tests.integration.tabular.test_tabular_materialization_provenance_modes import (
    _columns,
    _datatable,
    _mapping,
    _patch_rows,
    _seed_entity_type,
)


def test_large_explicit_property_mode_keeps_complete_row_evidence(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Large explicit property requests use the bounded equivalent contract."""

    _seed_entity_type(db_session, project, "account")
    table = _datatable(
        db_session,
        project,
        name="Large Accounts",
        columns=_columns(
            "account_id",
            "account_name",
            "region",
            "tier",
            "payload",
            "opened_on",
            "opened_at",
        ),
        pk_columns=["account_id"],
        row_count=3,
    )
    mapping = _mapping(
        db_session,
        table,
        property_provenance_mode="property",
        extra_property_mappings=[
            {"property": "payload", "column": "payload", "type": "json"},
            {"property": "opened_on", "column": "opened_on", "type": "date"},
            {"property": "opened_at", "column": "opened_at", "type": "datetime"},
        ],
    )
    _patch_rows(
        monkeypatch,
        {
            table.id: [
                {
                    "account_id": f"acct-{index}",
                    "account_name": f"Account {index}",
                    "region": "NA",
                    "tier": "gold",
                    "payload": {"z": [1, 2.0, True, {"a": False}], "a": None},
                    "opened_on": date(2025, 1, 2),
                    "opened_at": datetime(2025, 1, 2, 3, 4, 5, tzinfo=UTC),
                }
                for index in range(3)
            ]
        },
    )
    monkeypatch.setattr(scale_policy, "LARGE_MATERIALIZATION_ROWS", 2)
    monkeypatch.setattr(materialization_core, "DEFAULT_ROW_WRITE_BATCH_SIZE", 2)
    set_based_pages: list[int] = []
    original_set_based = materialization_batching.write_tabular_property_provenance_set_based

    def track_set_based(*args: Any, **kwargs: Any) -> Any:
        set_based_pages.append(len(kwargs["contribution_ids"]))
        return original_set_based(*args, **kwargs)

    monkeypatch.setattr(
        materialization_batching,
        "write_tabular_property_provenance_set_based",
        track_set_based,
    )

    run = materialize_tabular_ontology_mapping(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    db_session.commit()

    assert run.status == "completed"
    assert run.entity_count == 3
    assert (
        db_session.scalar(
            select(func.count())
            .select_from(OntologyPropertyProvenance)
            .where(col(OntologyPropertyProvenance.mapping_id) == mapping.id)
        )
        == 21
    )
    contributions = db_session.exec(
        select(EntityTabularContribution).where(
            col(EntityTabularContribution.materialization_run_id) == run.id
        )
    ).all()
    assert len(contributions) == 3
    assert all(
        contribution.source_columns["region"] == "NA"
        and contribution.source_columns["tier"] == "gold"
        for contribution in contributions
    )
    provenance = db_session.exec(
        select(OntologyPropertyProvenance).where(
            col(OntologyPropertyProvenance.materialization_run_id) == run.id
        )
    ).all()
    by_row_and_property = {
        (item.source_locator["row_key"], item.property_name): item for item in provenance
    }
    for contribution in contributions:
        expected = {
            "canonical_name": (
                f"Account {contribution.source_columns['account_id'].split('-')[-1]}",
                ["account_name"],
            ),
            "_identity.account_id": (contribution.source_columns["account_id"], ["account_id"]),
            "region": ("NA", ["region"]),
            "tier": ("gold", ["tier"]),
            "payload": (
                {"z": [1, 2.0, True, {"a": False}], "a": None},
                ["payload"],
            ),
            "opened_on": (date(2025, 1, 2), ["opened_on"]),
            "opened_at": (
                datetime(2025, 1, 2, 3, 4, 5, tzinfo=UTC),
                ["opened_at"],
            ),
        }
        for property_name, (value, source_columns) in expected.items():
            item = by_row_and_property[(contribution.row_key, property_name)]
            assert item.target_kind == "entity_property"
            assert item.entity_id == contribution.entity_id
            assert item.value_fingerprint == value_fingerprint(value), property_name
            assert item.value_type == {
                "payload": "object",
                "opened_on": "date",
                "opened_at": "datetime",
            }.get(property_name, "string")
            assert item.source_columns == source_columns
            assert item.identity_values == {"account_id": contribution.source_columns["account_id"]}
            assert item.source_locator == {"row_key": contribution.row_key}
            assert item.output_locator == {"property": property_name}
    policy = run.execution_options["large_run_policy"]
    assert policy["effective"]["property_provenance_mode"] == "property"
    assert policy["overrides"]["property_provenance_mode"] is False
    assert policy["implementations"]["property_provenance"] == "set_based_spill"
    assert policy["telemetry"]["property_provenance_rows"] == 21
    assert policy["telemetry"]["property_provenance_inserted"] == 21
    assert policy["telemetry"]["property_provenance_updated"] == 0
    assert policy["telemetry"]["property_provenance_reused"] == 0
    assert policy["telemetry"]["property_provenance_deleted"] == 0
    assert set_based_pages == [2, 1]

    source_transaction = DataTableTransaction(
        datatable_id=table.id,
        transaction_type="snapshot",
        parquet_object_key="archive-test.parquet",
        row_count=3,
        effective_row_count=3,
        committed_at=datetime.now(timezone.utc),
        schema_snapshot=[],
        idempotency_key="archive-test-transaction",
    )
    db_session.add(source_transaction)
    db_session.commit()
    table.live_transaction_id = source_transaction.id
    db_session.add(table)
    for item in provenance:
        item.emitter = {"stale": True}
        item.confidence = 0.25
        item.review_status = "needs_review"
    db_session.commit()

    rerun = materialize_tabular_ontology_mapping(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    db_session.commit()
    assert rerun.status == "completed"
    db_session.expire_all()
    assert all(
        contribution.source_transaction_id == source_transaction.id
        for contribution in contributions
    )
    assert (
        db_session.scalar(
            select(func.count())
            .select_from(OntologyPropertyProvenance)
            .where(col(OntologyPropertyProvenance.mapping_id) == mapping.id)
        )
        == 21
    )
    assert set_based_pages == [2, 1, 2, 1]
    rerun_provenance = db_session.exec(
        select(OntologyPropertyProvenance).where(
            col(OntologyPropertyProvenance.materialization_run_id) == rerun.id
        )
    ).all()
    assert len(rerun_provenance) == 21
    assert all(item.source_transaction_id == source_transaction.id for item in rerun_provenance)
    assert all(item.emitter != {"stale": True} for item in rerun_provenance)
    assert all(item.confidence != 0.25 for item in rerun_provenance)
    assert all(item.review_status == "accepted" for item in rerun_provenance)
    rerun_policy = rerun.execution_options["large_run_policy"]
    assert rerun_policy["telemetry"]["property_provenance_updated"] == 21


def test_small_property_provenance_rerun_writes_only_semantic_delta(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed_entity_type(db_session, project, "account")
    table = _datatable(
        db_session,
        project,
        name="Delta Accounts",
        columns=_columns("account_id", "account_name", "region", "tier"),
        pk_columns=["account_id"],
        row_count=1,
    )
    mapping = _mapping(db_session, table, property_provenance_mode="property")
    source_row = {
        "account_id": "acct-delta",
        "account_name": "Delta Account",
        "region": "NA",
        "tier": "gold",
    }
    _patch_rows(monkeypatch, {table.id: [source_row]})

    def snapshot() -> dict[str, tuple[str, str, str, str]]:
        return {
            property_name: (row_id, fingerprint, run_id, xmin)
            for property_name, row_id, fingerprint, run_id, xmin in db_session.execute(
                text(
                    """
                    SELECT property_name, id::text, value_fingerprint,
                           materialization_run_id::text, xmin::text
                    FROM ontology_property_provenance
                    WHERE mapping_id = :mapping_id
                      AND target_kind = 'entity_property'
                    ORDER BY property_name
                    """
                ),
                {"mapping_id": mapping.id},
            )
        }

    first = materialize_tabular_ontology_mapping(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    db_session.commit()
    assert first.status == "completed"
    original = snapshot()
    assert set(original) == {"canonical_name", "_identity.account_id", "region", "tier"}

    unchanged = materialize_tabular_ontology_mapping(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    db_session.commit()
    assert unchanged.status == "completed"
    assert snapshot() == original
    unchanged_telemetry = unchanged.execution_options["large_run_policy"]["telemetry"]
    assert unchanged_telemetry["property_provenance_inserted"] == 0
    assert unchanged_telemetry["property_provenance_updated"] == 0
    assert unchanged_telemetry["property_provenance_reused"] == 4

    source_row["region"] = "EU"
    changed = materialize_tabular_ontology_mapping(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    db_session.commit()
    assert changed.status == "completed"
    after_change = snapshot()
    assert {
        name for name in original if original[name] != after_change[name]
    } == {"region"}
    assert after_change["region"][1] == value_fingerprint("EU")
    changed_telemetry = changed.execution_options["large_run_policy"]["telemetry"]
    assert changed_telemetry["property_provenance_inserted"] == 0
    assert changed_telemetry["property_provenance_updated"] == 1
    assert changed_telemetry["property_provenance_reused"] == 3
