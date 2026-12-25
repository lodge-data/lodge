"""Source-defined identifier claims stay in place across materialization reruns."""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.orm.attributes import flag_modified
from sqlmodel import Session, col, select

from backend.core.db.owner_operations import analyze_table
from backend.models.knowledge.identity_resolution import EntityIdentifierClaim
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import EntityTabularContribution
from backend.modules.ontology.tabular_mapping import materialize_tabular_ontology_mapping
from backend.modules.ontology.tabular_mapping.identifiers import persistence
from backend.modules.ontology.tabular_mapping.identifiers.run_dedup import (
    deduplicate_identifier_claim_values,
    prepare_materialization_identifier_claims,
)
from backend.modules.ontology.tabular_mapping.materialization import inserts
from backend.modules.ontology.tabular_mapping.materialization.run_scratch import RunScratch
from backend.modules.ontology.tabular_mapping.materialization.state import MaterializedRows
from backend.tests.integration.tabular.test_tabular_materialization_provenance_modes import (
    _columns,
    _datatable,
    _mapping,
    _patch_rows,
    _seed_entity_type,
)
from backend.tests.support.database_roles import system_scope

_ROWS = [
    {"account_id": "https://openalex.org/W1", "account_name": "Acme", "region": "NA", "tier": "g"},
    {"account_id": "https://openalex.org/W2", "account_name": "Beta", "region": "EU", "tier": "s"},
]


def _claims(session: Session, project: Project) -> list[EntityIdentifierClaim]:
    session.expire_all()
    return list(
        session.scalars(
            select(EntityIdentifierClaim)
            .where(col(EntityIdentifierClaim.project_id) == project.id)
            .order_by(col(EntityIdentifierClaim.normalized_value).asc())
        ).all()
    )


def _contribution_ids(session: Session, project: Project) -> set[uuid.UUID]:
    return set(
        session.scalars(
            select(EntityTabularContribution.id).where(
                col(EntityTabularContribution.project_id) == project.id
            )
        ).all()
    )


def _claim_tuple_versions(session: Session, project: Project) -> dict[uuid.UUID, str]:
    return {
        claim_id: version
        for claim_id, version in session.execute(
            text(
                "SELECT id, xmin::text FROM entity_identifier_claims WHERE project_id = :project_id"
            ),
            {"project_id": project.id},
        )
    }


def _materialize(session: Session, project: Project, mapping, table):
    run = materialize_tabular_ontology_mapping(
        session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    session.commit()
    assert run.status == "completed"
    return run


@pytest.fixture
def claim_mapping(db_session: Session, project: Project):
    _seed_entity_type(db_session, project, "account")
    table = _datatable(
        db_session,
        project,
        name="Accounts",
        columns=_columns("account_id", "account_name", "region", "tier"),
        pk_columns=["account_id"],
        row_count=2,
    )
    mapping = _mapping(
        db_session,
        table,
        property_provenance_mode="row",
        emit_identifier_claims=True,
    )
    return mapping, table


def test_identical_rerun_keeps_existing_claim_rows(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    claim_mapping,
) -> None:
    mapping, table = claim_mapping
    _patch_rows(monkeypatch, {table.id: _ROWS})
    first_materialization = _materialize(db_session, project, mapping, table)
    first = _claims(db_session, project)
    assert [claim.normalized_value for claim in first] == ["W1", "W2"]
    assert all(claim.revoked_at is None for claim in first)
    first_ids = [claim.id for claim in first]
    first_created = [claim.created_at for claim in first]
    first_run_ids = [claim.projection_run_id for claim in first]
    first_tuple_versions = _claim_tuple_versions(db_session, project)

    second_materialization = _materialize(db_session, project, mapping, table)
    second = _claims(db_session, project)

    assert [claim.id for claim in second] == first_ids
    assert [claim.created_at for claim in second] == first_created
    assert all(claim.revoked_at is None for claim in second)
    # Unchanged entity, contribution, and claim evidence retain the projection
    # that last changed them. The distinct completed materialization run is the
    # audit record that this run re-observed the same source evidence.
    assert second_materialization.id != first_materialization.id
    assert first_materialization.status == second_materialization.status == "completed"
    live_contributions = _contribution_ids(db_session, project)
    assert live_contributions
    assert {claim.entity_tabular_contribution_id for claim in second} == live_contributions
    assert {claim.metadata_json["tabular_contribution_id"] for claim in second} == {
        str(contribution_id) for contribution_id in live_contributions
    }
    assert [claim.projection_run_id for claim in second] == first_run_ids
    # xmin changes on every PostgreSQL row UPDATE, including HOT updates. Its
    # stability proves the rerun issued zero physical claim-row updates.
    assert _claim_tuple_versions(db_session, project) == first_tuple_versions
    contribution_projection_ids = set(
        db_session.scalars(
            select(EntityTabularContribution.projection_run_id).where(
                col(EntityTabularContribution.id).in_(live_contributions)
            )
        )
    )
    assert None not in contribution_projection_ids
    assert contribution_projection_ids == set(first_run_ids)


def test_changed_identifier_value_replaces_the_row_claim(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    claim_mapping,
) -> None:
    mapping, table = claim_mapping
    _patch_rows(monkeypatch, {table.id: _ROWS})
    _materialize(db_session, project, mapping, table)
    first = {claim.normalized_value: claim for claim in _claims(db_session, project)}
    assert set(first) == {"W1", "W2"}
    unchanged_id = first["W1"].id

    changed_rows = [
        _ROWS[0],
        {**_ROWS[1], "account_id": "https://openalex.org/W3"},
    ]
    _patch_rows(monkeypatch, {table.id: changed_rows})
    _materialize(db_session, project, mapping, table)
    second = _claims(db_session, project)
    assert {claim.normalized_value for claim in second if claim.revoked_at is None} == {"W1", "W3"}
    live_contributions = _contribution_ids(db_session, project)
    active = {
        claim.normalized_value: claim
        for claim in second
        if claim.entity_tabular_contribution_id in live_contributions
    }

    assert set(active) == {"W1", "W3"}
    assert active["W1"].id == unchanged_id
    assert active["W3"].id not in {claim.id for claim in first.values()}
    # Keep the historical row and ID while explicitly retiring its claim.
    stale = next(claim for claim in second if claim.normalized_value == "W2")
    assert stale.id == first["W2"].id
    assert stale.entity_tabular_contribution_id is None
    assert stale.revoked_at is not None
    assert len(second) == 3


def test_changed_claim_evidence_refreshes_provenance_in_place(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    claim_mapping,
) -> None:
    mapping, table = claim_mapping
    _patch_rows(monkeypatch, {table.id: _ROWS})
    _materialize(db_session, project, mapping, table)
    first = _claims(db_session, project)[0]
    first_id = first.id
    first_projection_run_id = first.projection_run_id

    config = dict(mapping.mapping_config)
    identity_resolution = dict(config["identity_resolution"])
    specs = [dict(spec) for spec in identity_resolution["identifier_claims"]]
    specs[0]["confidence"] = 0.75
    identity_resolution["identifier_claims"] = specs
    config["identity_resolution"] = identity_resolution
    mapping.mapping_config = config
    flag_modified(mapping, "mapping_config")
    db_session.add(mapping)
    db_session.commit()

    _materialize(db_session, project, mapping, table)
    changed = _claims(db_session, project)[0]

    assert changed.id == first_id
    assert changed.confidence == 0.75
    assert changed.projection_run_id != first_projection_run_id


def test_run_scratch_observes_actual_claim_ids_without_rewriting_exact_repeats(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    claim_mapping,
) -> None:
    mapping, table = claim_mapping
    _patch_rows(monkeypatch, {table.id: _ROWS})
    run = _materialize(db_session, project, mapping, table)
    first, second = _claims(db_session, project)
    scratch = RunScratch(db_session, run_id=run.id)
    physical = _claim_tuple_versions(db_session, project)

    def value_for(claim: EntityIdentifierClaim) -> dict[str, Any]:
        value = {
            column.name: getattr(claim, column.name)
            for column in EntityIdentifierClaim.__table__.columns  # type: ignore[attr-defined]
        }
        value["id"] = uuid.uuid4()
        return value

    first_batch = MaterializedRows(
        scratch=scratch,
        pending_identifier_claim_values=[value_for(first)],
        identifier_claim_count=1,
    )
    first_timings = inserts.persist_materialized_row_inserts(db_session, first_batch)
    assert "identifier_claims" in first_timings
    db_session.commit()

    second_value = value_for(second)
    mixed_batch = MaterializedRows(
        scratch=RunScratch(db_session, run_id=run.id, generation=scratch.generation),
        pending_identifier_claim_values=[value_for(first), second_value],
        identifier_claim_count=2,
    )
    mixed_timings = inserts.persist_materialized_row_inserts(db_session, mixed_batch)
    assert len(mixed_batch.pending_identifier_claim_values) == 2
    assert mixed_batch.identifier_claim_count == 1
    assert "identifier_claims" in mixed_timings
    db_session.commit()

    repeated_batch = MaterializedRows(
        scratch=RunScratch(db_session, run_id=run.id, generation=scratch.generation),
        pending_identifier_claim_values=[value_for(first), value_for(second)],
        identifier_claim_count=2,
    )
    repeated_timings = inserts.persist_materialized_row_inserts(db_session, repeated_batch)

    assert len(repeated_batch.pending_identifier_claim_values) == 2
    assert repeated_batch.identifier_claim_count == 0
    assert "identifier_claim_first_seen" in repeated_timings
    assert "identifier_claims" in repeated_timings
    assert len(_claims(db_session, project)) == 2
    assert _claim_tuple_versions(db_session, project) == physical


def test_run_claim_gate_is_retry_safe_and_preserves_distinct_claim_keys(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    claim_mapping,
) -> None:
    mapping, table = claim_mapping
    _patch_rows(monkeypatch, {table.id: _ROWS})
    run = _materialize(db_session, project, mapping, table)
    seed = _claims(db_session, project)[0]
    scratch = RunScratch(db_session, run_id=run.id)
    value = {
        column.name: getattr(seed, column.name)
        for column in EntityIdentifierClaim.__table__.columns  # type: ignore[attr-defined]
    }

    first = MaterializedRows(
        scratch=scratch, pending_reused_identifier_claim_values=[value], identifier_claim_count=1
    )
    prepare_materialization_identifier_claims(db_session, first)
    assert first.identifier_claim_count == 1
    db_session.rollback()
    resumed = MaterializedRows(
        scratch=RunScratch(db_session, run_id=run.id, generation=scratch.generation),
        pending_reused_identifier_claim_values=[value],
        identifier_claim_count=1,
    )
    prepare_materialization_identifier_claims(db_session, resumed)
    assert resumed.identifier_claim_count == 1
    db_session.commit()

    repeated = {**value, "id": uuid.uuid4()}
    distinct_locator = {
        **repeated,
        "id": uuid.uuid4(),
        "source_locator": {**(value["source_locator"] or {}), "row_key": "another-row"},
    }
    conflicting_value = {
        **repeated,
        "id": uuid.uuid4(),
        "normalized_value": f"{value['normalized_value']}-conflict",
    }
    changed_evidence = {
        **repeated,
        "id": uuid.uuid4(),
        "confidence": 0.5,
    }
    retained = deduplicate_identifier_claim_values(
        [repeated, distinct_locator, conflicting_value, changed_evidence],
    )
    assert retained == [changed_evidence, distinct_locator, conflicting_value]
    assert retained[0]["confidence"] == 0.5
    assert retained[1]["source_locator"]["row_key"] == "another-row"
    assert retained[2]["normalized_value"].endswith("-conflict")

    assert persistence.persist_identifier_claim_values(db_session, retained) == 3
    db_session.commit()
    persisted = _claims(db_session, project)
    assert any(
        claim.source_locator["row_key"] == "another-row"
        for claim in persisted
        if claim.source_locator
    )
    assert any(claim.normalized_value.endswith("-conflict") for claim in persisted)
    refreshed = next(claim for claim in persisted if claim.id == seed.id)
    assert refreshed.confidence == 0.5


_PLAN_CLAIM_ROWS = 50_000
#: Staged rows per probe batch; every 500th seeded value.
_PLAN_STAGED_EVERY = 500
#: The materialization's own staging table is still alive in the test
#: transaction, so the probe stages under its own name.
_PROBE_TABLE = "tmp_identifier_claim_plan_probe"


def _plan_nodes(node: dict[str, Any]) -> Iterator[dict[str, Any]]:
    yield node
    for child in node.get("Plans", []):
        yield from _plan_nodes(child)


@pytest.mark.parametrize("staged_every", [_PLAN_STAGED_EVERY, 2])
def test_rerun_match_probes_the_active_source_key_index(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    claim_mapping,
    staged_every: int,
) -> None:
    """A batch small next to the table probes the index once per staged row."""

    mapping, table = claim_mapping
    _patch_rows(monkeypatch, {table.id: _ROWS})
    _materialize(db_session, project, mapping, table)
    seed = _claims(db_session, project)[0]
    db_session.execute(
        text(
            """
            INSERT INTO entity_identifier_claims (
              id, created_at, updated_at, tenant_id, project_id, project_branch_id,
              entity_id, entity_type_name, namespace_id, namespace_name, raw_value,
              normalized_value, source_asset_kind, source_asset_id, source_locator,
              confidence, validation_status, metadata_json
            )
            SELECT
              md5('claim-' || value::text)::uuid, now(), now(), :tenant_id, :project_id,
              NULL, :entity_id, :entity_type_name, :namespace_id, :namespace_name,
              'W' || value::text, 'W' || value::text, :source_asset_kind,
              :source_asset_id, jsonb_build_object('row_key', 'row-' || value::text),
              1.0, 'valid', CAST(:metadata_json AS jsonb)
            FROM generate_series(1, :rows) value
            """
        ),
        {
            "tenant_id": project.tenant_id,
            "project_id": project.id,
            "entity_id": seed.entity_id,
            "entity_type_name": seed.entity_type_name,
            "namespace_id": seed.namespace_id,
            "namespace_name": seed.namespace_name,
            "source_asset_kind": seed.source_asset_kind,
            "source_asset_id": seed.source_asset_id,
            "metadata_json": json.dumps(seed.metadata_json),
            "rows": _PLAN_CLAIM_ROWS,
        },
    )
    analyze_table(db_session, "entity_identifier_claims")
    db_session.execute(
        text(
            f"CREATE TEMPORARY TABLE {_PROBE_TABLE} "
            "(LIKE entity_identifier_claims INCLUDING DEFAULTS) ON COMMIT DROP"
        )
    )
    db_session.execute(
        text(
            f"INSERT INTO {_PROBE_TABLE} "
            "SELECT * FROM entity_identifier_claims WHERE project_id = :project_id "
            "AND source_locator->>'row_key' LIKE 'row-%' "
            "AND CAST(substr(normalized_value, 2) AS integer) % :every = 0"
        ),
        {"project_id": project.id, "every": staged_every},
    )
    # The probe is this session's own temporary table, so it analyzes directly.
    db_session.execute(text(f"ANALYZE {_PROBE_TABLE}"))
    # The materialization's revoke pass left nested loops disabled for this
    # transaction; the merge re-enables them right before its probe.
    db_session.execute(text("SET LOCAL enable_nestloop = on"))
    matched_sql = persistence._matched_claims_sql(
        staged_relation=_PROBE_TABLE, claim_table="entity_identifier_claims"
    )
    plan = db_session.execute(
        text(
            f"""
            EXPLAIN (FORMAT JSON)
            {matched_sql}
            """
        )
    ).scalar_one()
    nodes = list(_plan_nodes(plan[0]["Plan"]))
    index_scans = [
        node
        for node in nodes
        if node.get("Index Name") == "ix_id_claims_active_source_key"
        and all(
            f"staged.{column}" in str(node.get("Index Cond", ""))
            for column in ("project_id", "entity_id", "normalized_value", "source_asset_id")
        )
    ]
    assert index_scans, json.dumps(plan, indent=2)
    assert not any(
        node.get("Relation Name") == "entity_identifier_claims"
        and node.get("Node Type") == "Seq Scan"
        for node in nodes
    ), json.dumps(plan, indent=2)

    superseded_sql = persistence._superseded_claims_sql(
        live_relation=_PROBE_TABLE,
        claim_table="entity_identifier_claims",
    )
    assert "CROSS JOIN LATERAL" in superseded_sql
    assert "OFFSET 0" in superseded_sql
    # Planned as the system worker that runs materializations: row security keeps the
    # JSON columns out of the index condition for any other role.
    with system_scope(db_session):
        superseded_plan = db_session.execute(
            text(
                f"""
                EXPLAIN (FORMAT JSON)
                {superseded_sql}
                """
            )
        ).scalar_one()
    superseded_nodes = list(_plan_nodes(superseded_plan[0]["Plan"]))
    assert any(
        node.get("Index Name") == "ix_id_claims_active_source_key"
        and all(
            f"live.{column}" in str(node.get("Index Cond", ""))
            for column in ("project_id", "entity_id", "normalized_value", "source_asset_id")
        )
        and "live.metadata_json" in str(node.get("Index Cond", ""))
        and "live.source_locator" in str(node.get("Index Cond", ""))
        for node in superseded_nodes
    ), json.dumps(superseded_plan, indent=2)
    assert not any(
        node.get("Relation Name") == "entity_identifier_claims"
        and node.get("Node Type") == "Seq Scan"
        for node in superseded_nodes
    ), json.dumps(superseded_plan, indent=2)
