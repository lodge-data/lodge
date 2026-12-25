"""Failed runs recover entity work by comparing persisted outputs exactly."""
# ruff: noqa: F811

import uuid
from collections import Counter

import pytest
from sqlmodel import col, select

from backend.models.knowledge.entities import Entity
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


@pytest.mark.parametrize("damage", ["revoked", "missing", "modified", "duplicate"])
@pytest.mark.parametrize("aggregation", ["row_per_entity", "latest_per_identity", "time_series"])
def test_failed_entity_phase_recovery_verifies_outputs_after_scratch_reclamation(
    db_session,
    project,
    monkeypatch,
    ledger,
    aggregation,
    damage,
):
    from sqlalchemy import text

    from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
    from backend.modules.ontology.tabular_mapping.materialization import (
        core,
        native_store,
        scratch_reclamation,
    )
    from backend.modules.ontology.tabular_mapping.materialization.provenance import _fail_run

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
    mapping.mapping_config = {**mapping.mapping_config, "aggregation": aggregation}
    if aggregation == "latest_per_identity":
        mapping.mapping_config = {**mapping.mapping_config, "latest_recency_column": "observed_at"}
    if aggregation == "time_series":
        mapping.mapping_config = {
            **mapping.mapping_config,
            "property_mappings": [{"property": "region", "column": "region", "type": "string"}],
            "time_series_properties": [
                {
                    "property": "score",
                    "timestamp_column": "observed_at",
                    "value_column": "tier",
                    "value_type": "number",
                    "shadow": "latest",
                }
            ],
        }
    db_session.add(mapping)
    rows_by_table = {table.id: [_row(1)], target_table.id: [{"region": "NA"}]}
    if aggregation != "row_per_entity":
        rows_by_table[table.id].append({**_row(1, date="2025-01-01"), "tier": "3"})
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

    class RelationshipFailed(RuntimeError):
        pass

    def fail_relationships(*args, **kwargs):
        raise RelationshipFailed("injected relationship finalization failure")

    with monkeypatch.context() as failure:
        failure.setattr(core, "finalize_post_row_outputs", fail_relationships)
        with pytest.raises(RelationshipFailed):
            _run(db_session, mapping, table, project, checkpoint=db_session.commit)
    db_session.rollback()
    failed = db_session.scalars(
        select(TabularOntologyMaterializationRun).where(
            col(TabularOntologyMaterializationRun.mapping_id) == mapping.id,
        )
    ).one()
    _fail_run(db_session, failed, "injected relationship failure")
    db_session.commit()
    assert (
        db_session.scalar(
            text(
                "SELECT rows_committed FROM tabular_materialization_run_cursors WHERE run_id=:run"
            ),
            {"run": failed.id},
        )
        == 1
    )
    # Use the real reaper: the new run cannot inherit scratch or certify a
    # completed baseline, but persisted entity products remain authoritative.
    while scratch_reclamation.delete_terminal_scratch_batch(db_session):
        db_session.commit()
    db_session.commit()
    before = _physical(db_session, project.id, 1)
    before.pop("bundles")
    before.pop("entity_timeseries_source_refs")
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
    recovered = _run(db_session, mapping, table, project, checkpoint=db_session.commit)
    assert recovered.execution_options["input_delta"]["selection_mode"] == "full"
    assert not recovered.execution_options["input_delta"].get("entity_baseline_run_id")
    assert claim_count(recovered) == 1
    after = _physical(db_session, project.id, 1)
    after.pop("bundles")
    after.pop("entity_timeseries_source_refs")
    assert after == before
    # The contribution writer receives the candidate, but its conflict guard
    # must leave the existing tuple untouched (checked by _physical above).
    assert writes == {"persist_entity_tabular_contribution_values": 1}, writes
    logical = db_session.execute(
        text(
            "SELECT source.canonical_name, target.canonical_name "
            "FROM ontology_relationship_edges edge "
            "JOIN entities source ON source.id=edge.from_entity_id "
            "JOIN entities target ON target.id=edge.to_entity_id "
            "WHERE edge.project_id=:project AND edge.relationship_type='account_in_region'"
        ),
        {"project": project.id},
    ).all()
    assert [tuple(row) for row in logical] == [("Account 1", "NA")]

    # Remove the completed certificate from eligibility by introducing an
    # actual failed attempt, then independently damage each persisted product.
    with monkeypatch.context() as failure:
        failure.setattr(core, "finalize_post_row_outputs", fail_relationships)
        with pytest.raises(RelationshipFailed):
            _run(db_session, mapping, table, project, checkpoint=db_session.commit)
    db_session.rollback()
    later_failed = db_session.scalars(
        select(TabularOntologyMaterializationRun).where(
            col(TabularOntologyMaterializationRun.mapping_id) == mapping.id,
            col(TabularOntologyMaterializationRun.status) == "running",
        )
    ).one()
    _fail_run(db_session, later_failed, "injected relationship failure")
    db_session.execute(
        text(
            "UPDATE entities SET canonical_name='damaged' WHERE id IN (SELECT entity_id "
            "FROM entity_tabular_contributions WHERE mapping_id=:mapping)"
        ),
        {"mapping": mapping.id},
    )
    db_session.execute(
        text(
            "UPDATE entity_tabular_contributions SET source_columns='{}'::jsonb WHERE "
            "mapping_id=:mapping"
        ),
        {"mapping": mapping.id},
    )
    if damage == "missing":
        db_session.execute(
            text(
                "DELETE FROM entity_identifier_claims WHERE metadata_json->>'mapping_id'=:mapping"
            ),
            {"mapping": str(mapping.id)},
        )
        db_session.execute(
            text("DELETE FROM entity_tabular_contributions WHERE mapping_id=:mapping"),
            {"mapping": mapping.id},
        )
    elif damage == "duplicate":
        from backend.models.base import utcnow
        from backend.models.knowledge.identity_resolution import EntityIdentifierClaim

        original_claim = db_session.scalars(
            select(EntityIdentifierClaim).where(
                EntityIdentifierClaim.metadata_json["mapping_id"].astext == str(mapping.id),
                col(EntityIdentifierClaim.revoked_at).is_(None),
            )
        ).one()
        db_session.add(
            EntityIdentifierClaim(
                **{
                    **original_claim.model_dump(),
                    "id": uuid.uuid4(),
                    "created_at": utcnow(),
                }
            )
        )
    else:
        assignment = "revoked_at=now()" if damage == "revoked" else "confidence=0.2"
        db_session.execute(
            text(
                f"UPDATE entity_identifier_claims SET {assignment} "
                "WHERE metadata_json->>'mapping_id'=:mapping"
            ),
            {"mapping": str(mapping.id)},
        )
    db_session.commit()
    writes.clear()
    repaired = _run(db_session, mapping, table, project, checkpoint=db_session.commit)
    assert claim_count(repaired) == 1
    assert writes["persist_entity_tabular_contribution_values"] == 1, writes
    assert writes["_persist_identifier_claim_values_owned"] == 1, writes
    assert (
        db_session.scalar(
            text(
                "SELECT canonical_name FROM entities WHERE id IN (SELECT entity_id FROM "
                "entity_tabular_contributions WHERE mapping_id=:mapping)"
            ),
            {"mapping": mapping.id},
        )
        == "Account 1"
    )
    assert (
        db_session.scalar(
            text(
                "SELECT count(*) FROM entity_identifier_claims WHERE "
                "metadata_json->>'mapping_id'=:mapping AND revoked_at IS NULL"
            ),
            {"mapping": str(mapping.id)},
        )
        == 1
    )


def test_exact_entity_comparison_preserves_json_types_scope_and_duplicate_order(
    db_session, project
):
    from backend.modules.ontology.tabular_mapping.materialization.unchanged_outputs import (
        _entity_equal,
        _filter_by_id,
    )

    entity = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="account",
        canonical_name="Account",
        aliases=["Account"],
        properties={"nested": {"value": True}},
        context_summary="existing",
    )
    db_session.add(entity)
    db_session.commit()
    db_session.refresh(entity)
    value = entity.model_dump()
    expected = {**value, "properties": {"nested": {"value": 1}}}
    # JSONB boolean true differs from numeric one even nested inside an object.
    assert not _entity_equal(value, expected)
    assert _filter_by_id(db_session, [expected], Entity, _entity_equal) == 0
    # An earlier changed write and later original value must retain their order.
    duplicate_values = [expected, value]
    assert _filter_by_id(db_session, duplicate_values, Entity, _entity_equal) == 0
    assert duplicate_values == [expected, value]
    wrong_scope = [{**value, "project_branch_id": uuid.uuid4()}]
    assert _filter_by_id(db_session, wrong_scope, Entity, _entity_equal) == 0
    assert len(wrong_scope) == 1
    exact = [value]
    assert _filter_by_id(db_session, exact, Entity, _entity_equal) == 1
    assert exact == []
