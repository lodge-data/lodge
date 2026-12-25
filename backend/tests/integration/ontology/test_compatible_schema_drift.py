"""One rule for a source schema change, shared by contracts, sensors and runs.

A sync that adds a column (an upstream field, or Lodge's own sheet-position
column) leaves an approved mapping valid: the contract does not block, and the
run re-pins the mapping before it validates. A sync that removes a column the
mapping reads still blocks for a person.
"""

# ruff: noqa: F403,F405

from __future__ import annotations

from backend.models.events.domain_events import DomainEvent
from backend.modules.asset_graph.sensors.concrete.tabular_ontology import (
    tabular_ontology_on_datatable_materialized,
)
from backend.modules.assets import AssetKind
from backend.modules.ontology.asset_contracts.blocked import BLOCKED_PROJECTOR_ID
from backend.modules.ontology.asset_contracts.service import compile_ontology_contract
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import *  # noqa: F403

_STALE = "approved against an older table schema"


def _approved_accounts(session: Session, project: Project) -> tuple[DataTable, Any]:
    _seed_ontology(
        session, tenant_id=project.tenant_id, project_id=project.id, entity_types=["account"]
    )
    table = _datatable(
        session,
        project,
        name="Outreach Accounts",
        columns=_columns("account_id", "account_name"),
        pk_columns=["account_id"],
    )
    mapping = _mapping(
        session,
        table,
        entity_type="account",
        identity_columns=["account_id"],
        name_column="account_name",
    )
    session.commit()
    return table, mapping


def _resync(session: Session, table: DataTable, columns: list[dict[str, str]]) -> str:
    table.columns = columns
    session.add(table)
    session.commit()
    return schema_fingerprint(table)


def _entity_component(session: Session, project: Project, table: DataTable):
    contract = compile_ontology_contract(
        session,
        project_id=project.id,
        source_asset_kind=AssetKind.DATATABLE,
        source_asset_id=table.id,
        target_asset_key="tabular_ontology",
    )
    return contract, next(c for c in contract.components if c.key == "entity_projection_config")


def _materialize(session, project, table, mapping, monkeypatch):
    _patch_rows(monkeypatch, {table.id: [{"account_id": "acct-1", "account_name": "Acme"}]})
    run = materialize_tabular_ontology_mapping(
        session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    session.commit()
    return run


def test_added_column_keeps_the_contract_configured_without_writing(
    db_session: Session, project: Project
) -> None:
    table, mapping = _approved_accounts(db_session, project)
    pinned = mapping.schema_fingerprint
    _resync(db_session, table, [*table.columns, {"name": "__lodge_sheet_position", "type": "TEXT"}])

    contract, component = _entity_component(db_session, project, table)

    assert component.status == "configured"
    assert not any(_STALE in error for error in contract.blocking_errors)
    db_session.refresh(mapping)
    assert mapping.schema_fingerprint == pinned


def test_added_column_run_repins_the_mapping_and_completes(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    table, mapping = _approved_accounts(db_session, project)
    current = _resync(
        db_session, table, [*table.columns, {"name": "__lodge_sheet_position", "type": "TEXT"}]
    )

    run = _materialize(db_session, project, table, mapping, monkeypatch)

    db_session.refresh(mapping)
    assert run.status == "completed", run.failures
    assert mapping.schema_fingerprint == current
    assert mapping.mapping_config["schema_fingerprint"] == current


def test_removed_mapped_column_still_blocks_contract_and_run(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    table, mapping = _approved_accounts(db_session, project)
    pinned = mapping.schema_fingerprint
    _resync(db_session, table, _columns("account_id"))

    _, component = _entity_component(db_session, project, table)
    run = _materialize(db_session, project, table, mapping, monkeypatch)

    db_session.refresh(mapping)
    assert component.status == "stale"
    assert run.status == "failed"
    assert "different DataTable schema" in run.failures[0]["error"]
    assert mapping.schema_fingerprint == pinned


def test_sensor_dispatches_instead_of_blocking_after_an_added_column(
    db_session: Session, project: Project
) -> None:
    table, _ = _approved_accounts(db_session, project)
    _resync(db_session, table, [*table.columns, {"name": "__lodge_sheet_position", "type": "TEXT"}])
    event = DomainEvent(
        tenant_id=project.tenant_id,
        project_id=project.id,
        verb="datatable.materialized",
        asset_kind=AssetKind.DATATABLE.value,
        asset_id=table.id,
        payload={},
    )
    db_session.add(event)
    db_session.flush()

    requests = tabular_ontology_on_datatable_materialized(event=event, session=db_session)

    blocked = db_session.exec(
        select(OntologyProjectionRun).where(
            OntologyProjectionRun.source_asset_id == table.id,
            OntologyProjectionRun.projector_id == BLOCKED_PROJECTOR_ID,
        )
    ).all()
    assert requests
    assert blocked == []


def test_manual_run_after_an_added_column_freezes_the_current_schema(
    db_session: Session, project: Project
) -> None:
    from backend.modules.ontology.projection.async_runs import enqueue_materialization_run

    table, mapping = _approved_accounts(db_session, project)
    current = _resync(
        db_session, table, [*table.columns, {"name": "__lodge_row_sources", "type": "TEXT"}]
    )

    run = enqueue_materialization_run(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )

    assert run.schema_fingerprint == current
    assert mapping.schema_fingerprint == current
    assert mapping.mapping_config["schema_fingerprint"] == current
