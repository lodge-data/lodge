"""Dependency refresh rebuilds endpoints while reusing certified entity evidence."""
# ruff: noqa: F811

import uuid
from collections import Counter

import pytest
from sqlmodel import col, select

from backend.models.knowledge.entities import Entity
from backend.models.tables.tabular_ontology import EntityTabularContribution
from backend.modules.ontology import tabular_mapping
from backend.modules.ontology.tabular_mapping.identifiers import (
    persistence as identifier_persistence,
)
from backend.modules.ontology.tabular_mapping.materialization import input_plan, inserts
from backend.tests.integration.tabular.relationship_row_mode_support import _custom_mapping
from backend.tests.integration.tabular.test_tabular_materialization_incremental_lifecycle import (
    _physical,
    _row,
    _run,
)
from backend.tests.integration.tabular.test_tabular_materialization_provenance_modes import (
    _columns,
    _datatable,
    _mapping,
    _seed_entity_type,
)
from backend.tests.integration.tabular.test_tabular_materialization_relationship_row_mode import (
    _seed_relationship_type,
)
from backend.tests.integration.operations.test_transaction_changes import ledger  # noqa: F401
from backend.tests.support.row_stream_helpers import fake_arrow_open_row_stream_by_table

pytestmark = pytest.mark.integration


def test_dependency_only_refresh_reuses_entities_but_changes_relationship_endpoint(
    db_session,
    project,
    monkeypatch,
    ledger,
):
    from sqlalchemy import text

    from backend.modules.ontology.tabular_mapping.materialization import native_store

    monkeypatch.setattr(native_store, "_FREE_SPACE_RESERVE_BYTES", 32 * 1024 * 1024)
    monkeypatch.setattr(native_store, "_MIN_SCRATCH_BYTES", 32 * 1024 * 1024)
    monkeypatch.setenv("LODGE_TABULAR_RELATIONSHIP_LEDGER_MODE", "bundled")
    table, commit, _blobs, _opened = ledger
    table.columns = _columns("account_id", "account_name", "region", "tier", "observed_at")
    table.pk_columns = ["account_id"]
    _seed_entity_type(db_session, project, "account")
    _seed_entity_type(db_session, project, "region")
    _seed_relationship_type(
        db_session,
        project,
        name="account_in_region",
        from_entity_type="account",
        to_entity_type="region",
    )
    target_table = _datatable(
        db_session,
        project,
        name="Regions",
        columns=_columns("region"),
        pk_columns=["region"],
        row_count=1,
    )
    target_mapping = _custom_mapping(
        db_session,
        target_table,
        {
            "entity_type": "region",
            "identity_columns": ["region"],
            "name_column": "region",
            "property_mappings": [],
            "relationship_mappings": [],
            "property_provenance_mode": "row",
            "schema_fingerprint": tabular_mapping.schema_fingerprint(target_table),
        },
    )
    mapping = _mapping(
        db_session, table, property_provenance_mode="row", emit_identifier_claims=True
    )
    mapping.mapping_config = {
        **mapping.mapping_config,
        "relationship_mappings": [
            {
                "relationship_type": "account_in_region",
                "source_columns": ["region"],
                "target_mapping_id": str(target_mapping.id),
                "target_identity_columns": ["region"],
                "target_entity_type": "region",
            }
        ],
    }
    db_session.add(mapping)
    rows_by_table = {table.id: [_row(1)], target_table.id: [{"region": "NA"}]}
    source = fake_arrow_open_row_stream_by_table(rows_by_table)
    monkeypatch.setattr(tabular_mapping, "open_row_stream", source)
    monkeypatch.setattr(input_plan, "open_row_stream", source)
    _run(db_session, target_mapping, target_table, project)
    commit("snapshot", rows_by_table[table.id])
    db_session.commit()

    def claim_count(run):
        return db_session.scalar(
            text(
                "SELECT (metadata_json->>'identifier_claim_count')::int "
                "FROM ontology_projection_runs "
                "WHERE metadata_json->>'tabular_materialization_run_id'=:run_id "
                "AND metadata_json->>'identifier_claim_count' IS NOT NULL"
            ),
            {"run_id": str(run.id)},
        )

    baseline = _run(db_session, mapping, table, project)
    baseline_id = baseline.id
    before = _physical(db_session, project.id, 1)
    before.pop("bundles")
    assert claim_count(baseline) == 1

    def target_ids():
        return list(
            db_session.scalars(
                text(
                    "SELECT to_entity_id FROM ontology_relationship_evidence "
                    "WHERE projector_id=:projector"
                ),
                {"projector": f"tabular_relationship_join:{mapping.id}"},
            )
        )

    old_target = target_ids()[0]
    contribution = db_session.scalars(
        select(EntityTabularContribution).where(
            col(EntityTabularContribution.mapping_id) == target_mapping.id,
            col(EntityTabularContribution.relationship_id).is_(None),
        )
    ).one()
    # Target identity resolution may replace a mapping's canonical entity.
    # Persist that changed endpoint, then run normal target materialization closeout.
    original = db_session.get(Entity, old_target)
    replacement = Entity(**{**original.model_dump(), "id": uuid.uuid4()})
    db_session.add(replacement)
    db_session.flush()
    replacement_id = replacement.id
    contribution.entity_id = replacement_id
    db_session.add(contribution)
    db_session.commit()
    _run(db_session, target_mapping, target_table, project)
    writes = Counter()
    for owner, name in [
        (inserts, "persist_existing_tabular_entity_updates"),
        (inserts, "persist_entity_tabular_contribution_values"),
        (identifier_persistence, "_persist_identifier_claim_values_owned"),
    ]:
        original_writer = getattr(owner, name)

        def counted(*args, _name=name, _writer=original_writer, **kwargs):
            values = kwargs.get("values", args[1] if len(args) > 1 else [])
            writes[_name] += len(values)
            return _writer(*args, **kwargs)

        monkeypatch.setattr(owner, name, counted)
    refreshed = _run(db_session, mapping, table, project)
    assert refreshed.source_transaction_id == baseline.source_transaction_id
    assert (
        refreshed.execution_options["relationship_dependency_fingerprint"]
        != baseline.execution_options["relationship_dependency_fingerprint"]
    )
    assert refreshed.execution_options["input_delta"]["entity_baseline_run_id"] == str(baseline_id)
    assert claim_count(refreshed) == claim_count(baseline) == 1
    after = _physical(db_session, project.id, 1)
    after.pop("bundles")
    assert after == before
    assert writes == {"persist_entity_tabular_contribution_values": 1}, writes
    assert target_ids() == [replacement_id]
    assert replacement_id != old_target
    rebuilt = _run(db_session, mapping, table, project, force=True)
    assert not rebuilt.execution_options["input_delta"].get("entity_baseline_run_id")
    assert writes["persist_entity_tabular_contribution_values"] == 2, writes
    assert writes["_persist_identifier_claim_values_owned"] == 1, writes
    assert claim_count(rebuilt) == 1
    assert target_ids() == [replacement_id]
