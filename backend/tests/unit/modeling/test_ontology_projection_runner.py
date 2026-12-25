"""Unit coverage for ontology projection policy resolution."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import event as sqlalchemy_event
from sqlmodel import Session

import backend.modules.ontology.projection.policy_runner as policy_runner
import backend.modules.ontology.projection.runner as projection_runner
from backend.models.events.domain_events import DomainEvent
from backend.models.knowledge.ontology_projection_policies import OntologyProjectionPolicy
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.asset_graph.core.downstream_policy import (
    DOWNSTREAM_POLICY_IMMEDIATE,
    DOWNSTREAM_POLICY_MANUAL,
    DOWNSTREAM_POLICY_PIPELINE_DEFERRED,
)
from backend.modules.ontology.projection.runner import (
    CONTEXT_POLICY_ID,
    CONTEXT_POLICY_MODE,
    CONTEXT_TRIGGER_KIND,
    DEFAULT_PROJECTION_STAGE_ORDER,
    PROJECTION_POLICY_TERMINAL_ONLY,
    PROJECTION_TRIGGER_EVENT,
    ResolvedOntologyProjectionPolicy,
    normalize_projection_policy_mode,
    normalize_projection_stage_order,
    projection_request_for_document_entities_event,
    projection_requests_for_datatable_event,
    run_tabular_mapping_projection,
)
from backend.modules.ontology.tabular_mapping import schema_fingerprint

pytestmark = pytest.mark.unit


def _datatable(session: Session, project: Project) -> DataTable:
    table = DataTable(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Accounts",
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=[{"name": "account_id", "type": "TEXT"}],
        row_count=1,
        source_filename="accounts.csv",
    )
    session.add(table)
    session.commit()
    session.refresh(table)
    return table


def _mapping(session: Session, table: DataTable) -> TabularOntologyMapping:
    mapping = TabularOntologyMapping(
        tenant_id=table.tenant_id,
        project_id=table.project_id,
        datatable_id=table.id,
        version=1,
        status="active",
        name="Accounts mapping",
        schema_fingerprint=schema_fingerprint(table),
        mapping_config={
            "entity_type": "account",
            "identity_columns": ["account_id"],
            "name_column": "account_id",
            "property_mappings": [],
            "relationship_mappings": [],
            "schema_fingerprint": schema_fingerprint(table),
        },
    )
    session.add(mapping)
    session.commit()
    session.refresh(mapping)
    return mapping


def test_legacy_pipeline_deferred_maps_to_terminal_projection_mode() -> None:
    assert (
        normalize_projection_policy_mode(DOWNSTREAM_POLICY_PIPELINE_DEFERRED)
        == PROJECTION_POLICY_TERMINAL_ONLY
    )


def test_projection_stage_order_falls_back_when_incomplete() -> None:
    assert normalize_projection_stage_order(["stale_cleanup"]) == DEFAULT_PROJECTION_STAGE_ORDER


def test_projection_requests_use_legacy_immediate_policy(
    db_session: Session,
    project: Project,
) -> None:
    table = _datatable(db_session, project)
    mapping = _mapping(db_session, table)
    event = DomainEvent(
        tenant_id=project.tenant_id,
        verb="datatable.materialized",
        asset_kind="datatable",
        asset_id=table.id,
        project_id=project.id,
        payload={"downstream_policy": DOWNSTREAM_POLICY_IMMEDIATE},
    )

    requests = projection_requests_for_datatable_event(db_session, event)

    assert len(requests) == 1
    assert requests[0].asset_key == "tabular_ontology"
    assert requests[0].partition_key == str(mapping.id)
    assert requests[0].include_upstream is False
    assert requests[0].metadata[CONTEXT_TRIGGER_KIND] == PROJECTION_TRIGGER_EVENT
    assert requests[0].metadata[CONTEXT_POLICY_MODE] == DOWNSTREAM_POLICY_IMMEDIATE
    assert requests[0].metadata["ontology_projection_stage_order"] == list(
        DEFAULT_PROJECTION_STAGE_ORDER
    )


def test_projection_requests_reuse_resolved_policy_without_second_policy_query(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The sensor can share its policy resolution with dispatch construction."""

    table = _datatable(db_session, project)
    mapping = _mapping(db_session, table)
    event_row = DomainEvent(
        tenant_id=project.tenant_id,
        verb="datatable.materialized",
        asset_kind="datatable",
        asset_id=table.id,
        project_id=project.id,
        payload={},
    )
    resolved = ResolvedOntologyProjectionPolicy(
        policy_id="legacy:immediate",
        mode=DOWNSTREAM_POLICY_IMMEDIATE,
        target_asset_key="tabular_ontology",
        stage_order=DEFAULT_PROJECTION_STAGE_ORDER,
    )
    monkeypatch.setattr(policy_runner, "add_partition_key", lambda *_args: None)
    monkeypatch.setattr(
        policy_runner,
        "resolve_projection_policy_for_event",
        lambda *_args, **_kwargs: pytest.fail("policy was resolved twice"),
    )
    statements = 0

    def count_statement(*_args: object) -> None:
        nonlocal statements
        statements += 1

    sqlalchemy_event.listen(db_session.bind, "before_cursor_execute", count_statement)
    requests = projection_requests_for_datatable_event(
        db_session, event_row, policy=resolved
    )
    sqlalchemy_event.remove(db_session.bind, "before_cursor_execute", count_statement)

    assert [request.partition_key for request in requests] == [str(mapping.id)]
    # Only the active-mapping lookup remains; policy resolution is shared.
    assert statements == 1


def test_projection_runner_reuses_policy_for_contract_compilation(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A resolved policy is passed through setup instead of being reloaded."""

    table = _datatable(db_session, project)
    mapping = _mapping(db_session, table)
    policy = ResolvedOntologyProjectionPolicy(
        policy_id="legacy:immediate",
        mode=DOWNSTREAM_POLICY_IMMEDIATE,
        target_asset_key="tabular_ontology",
        stage_order=DEFAULT_PROJECTION_STAGE_ORDER,
        resolved_by_policy_lookup=True,
    )
    captured: dict[str, object] = {}
    contract = SimpleNamespace(
        mode="entities_only",
        status="configured",
        to_dict=lambda: {"mode": "entities_only"},
    )

    def fake_compile(*_args: object, **kwargs: object) -> object:
        captured["policy"] = kwargs["resolved_policy"]
        return contract

    sentinel = object()
    monkeypatch.setattr(
        "backend.modules.ontology.asset_contracts.service.compile_ontology_contract",
        fake_compile,
    )
    monkeypatch.setattr(
        projection_runner,
        "materialize_tabular_ontology_mapping",
        lambda *_args, **_kwargs: sentinel,
    )

    result = run_tabular_mapping_projection(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=None,
        trigger_kind="manual",
        policy=policy,
    )

    assert result is sentinel
    assert captured["policy"] is policy


def test_legacy_pipeline_deferred_event_does_not_dispatch(
    db_session: Session,
    project: Project,
) -> None:
    table = _datatable(db_session, project)
    _mapping(db_session, table)
    event = DomainEvent(
        tenant_id=project.tenant_id,
        verb="datatable.materialized",
        asset_kind="datatable",
        asset_id=table.id,
        project_id=project.id,
        payload={"downstream_policy": DOWNSTREAM_POLICY_PIPELINE_DEFERRED},
    )

    assert projection_requests_for_datatable_event(db_session, event) == ()


def test_projection_policy_row_can_disable_event_projection(
    db_session: Session,
    project: Project,
) -> None:
    table = _datatable(db_session, project)
    _mapping(db_session, table)
    db_session.add(
        OntologyProjectionPolicy(
            tenant_id=project.tenant_id,
            project_id=project.id,
            source_asset_kind="datatable",
            source_asset_id=table.id,
            target_asset_key="tabular_ontology",
            mode=DOWNSTREAM_POLICY_MANUAL,
        )
    )
    db_session.commit()
    event = DomainEvent(
        tenant_id=project.tenant_id,
        verb="datatable.materialized",
        asset_kind="datatable",
        asset_id=table.id,
        project_id=project.id,
        payload={"downstream_policy": DOWNSTREAM_POLICY_IMMEDIATE},
    )

    assert projection_requests_for_datatable_event(db_session, event) == ()


def test_projection_policy_row_dispatches_tabular_row_agent(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    table = _datatable(db_session, project)
    db_session.add(
        OntologyProjectionPolicy(
            tenant_id=project.tenant_id,
            project_id=project.id,
            source_asset_kind="datatable",
            source_asset_id=table.id,
            target_asset_key="tabular_ontology",
            mode=DOWNSTREAM_POLICY_IMMEDIATE,
            metadata_json={"tabular_entity_projection_mode": "agent_rows"},
        )
    )
    db_session.commit()
    event = DomainEvent(
        tenant_id=project.tenant_id,
        verb="datatable.materialized",
        asset_kind="datatable",
        asset_id=table.id,
        project_id=project.id,
        payload={},
    )

    resolved = policy_runner.resolve_projection_policy_for_event(db_session, event)
    statements = 0

    def count_statement(*_args: object) -> None:
        nonlocal statements
        statements += 1

    monkeypatch.setattr(policy_runner, "add_partition_key", lambda *_args: None)
    sqlalchemy_event.listen(db_session.bind, "before_cursor_execute", count_statement)
    requests = projection_requests_for_datatable_event(
        db_session, event, policy=resolved
    )
    sqlalchemy_event.remove(db_session.bind, "before_cursor_execute", count_statement)

    assert len(requests) == 1
    assert requests[0].asset_key == "tabular_agent_entities"
    assert requests[0].partition_key == str(table.id)
    assert requests[0].include_upstream is False
    assert requests[0].metadata[CONTEXT_TRIGGER_KIND] == PROJECTION_TRIGGER_EVENT
    assert requests[0].metadata[CONTEXT_POLICY_MODE] == DOWNSTREAM_POLICY_IMMEDIATE
    assert statements == 1


def test_project_policy_overrides_tenant_default_policy(
    db_session: Session,
    project: Project,
) -> None:
    table = _datatable(db_session, project)
    _mapping(db_session, table)
    db_session.add(
        OntologyProjectionPolicy(
            tenant_id=project.tenant_id,
            project_id=None,
            source_asset_kind="datatable",
            source_asset_id=None,
            target_asset_key="tabular_ontology",
            mode=DOWNSTREAM_POLICY_MANUAL,
        )
    )
    project_policy = OntologyProjectionPolicy(
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind="datatable",
        source_asset_id=table.id,
        target_asset_key="tabular_ontology",
        mode=DOWNSTREAM_POLICY_IMMEDIATE,
    )
    db_session.add(project_policy)
    db_session.commit()
    event = DomainEvent(
        tenant_id=project.tenant_id,
        verb="datatable.materialized",
        asset_kind="datatable",
        asset_id=table.id,
        project_id=project.id,
        payload={},
    )

    requests = projection_requests_for_datatable_event(db_session, event)

    assert len(requests) == 1
    assert requests[0].asset_key == "tabular_ontology"
    assert requests[0].metadata[CONTEXT_POLICY_ID] == str(project_policy.id)
    assert requests[0].metadata[CONTEXT_POLICY_MODE] == DOWNSTREAM_POLICY_IMMEDIATE


def test_projection_policy_ignores_same_asset_policy_from_other_project(
    db_session: Session,
    project: Project,
) -> None:
    table = _datatable(db_session, project)
    mapping = _mapping(db_session, table)
    other_project = Project(
        id=uuid.uuid4(),
        name="Other ontology project",
        owner_id=project.owner_id,
        tenant_id=project.tenant_id,
    )
    db_session.add(other_project)
    db_session.add(
        OntologyProjectionPolicy(
            tenant_id=project.tenant_id,
            project_id=other_project.id,
            source_asset_kind="datatable",
            source_asset_id=table.id,
            target_asset_key="tabular_ontology",
            mode=DOWNSTREAM_POLICY_MANUAL,
            metadata_json={"tabular_entity_projection_mode": "agent_rows"},
        )
    )
    db_session.commit()
    event = DomainEvent(
        tenant_id=project.tenant_id,
        verb="datatable.materialized",
        asset_kind="datatable",
        asset_id=table.id,
        project_id=project.id,
        payload={"downstream_policy": DOWNSTREAM_POLICY_IMMEDIATE},
    )

    requests = projection_requests_for_datatable_event(db_session, event)

    assert len(requests) == 1
    assert requests[0].asset_key == "tabular_ontology"
    assert requests[0].partition_key == str(mapping.id)
    assert requests[0].metadata[CONTEXT_POLICY_ID] == "legacy:immediate"


def test_terminal_policy_row_does_not_dispatch_from_event_sweep(
    db_session: Session,
    project: Project,
) -> None:
    table = _datatable(db_session, project)
    db_session.add(
        OntologyProjectionPolicy(
            tenant_id=project.tenant_id,
            project_id=project.id,
            source_asset_kind="datatable",
            source_asset_id=table.id,
            target_asset_key="tabular_ontology",
            mode=PROJECTION_POLICY_TERMINAL_ONLY,
            metadata_json={"tabular_entity_projection_mode": "agent_rows"},
        )
    )
    db_session.commit()
    event = DomainEvent(
        tenant_id=project.tenant_id,
        verb="datatable.materialized",
        asset_kind="datatable",
        asset_id=table.id,
        project_id=project.id,
        payload={},
    )

    assert projection_requests_for_datatable_event(db_session, event) == ()


def test_terminal_policy_row_dispatches_tabular_row_agent_at_pipeline_border(
    db_session: Session,
    project: Project,
) -> None:
    table = _datatable(db_session, project)
    db_session.add(
        OntologyProjectionPolicy(
            tenant_id=project.tenant_id,
            project_id=project.id,
            source_asset_kind="datatable",
            source_asset_id=table.id,
            target_asset_key="tabular_ontology",
            mode=PROJECTION_POLICY_TERMINAL_ONLY,
            metadata_json={"tabular_entity_projection_mode": "agent_rows"},
        )
    )
    db_session.commit()
    event = DomainEvent(
        tenant_id=project.tenant_id,
        verb="datatable.materialized",
        asset_kind="datatable",
        asset_id=table.id,
        project_id=project.id,
        payload={},
    )

    requests = projection_requests_for_datatable_event(
        db_session,
        event,
        allow_terminal_only=True,
    )

    assert len(requests) == 1
    assert requests[0].asset_key == "tabular_agent_entities"
    assert requests[0].partition_key == str(table.id)
    assert requests[0].include_upstream is False
    assert requests[0].metadata[CONTEXT_TRIGGER_KIND] == PROJECTION_TRIGGER_EVENT
    assert requests[0].metadata[CONTEXT_POLICY_MODE] == PROJECTION_POLICY_TERMINAL_ONLY


def test_document_entity_event_projection_uses_policy_metadata(
    db_session: Session,
    project: Project,
) -> None:
    document_id = uuid.uuid4()
    event = DomainEvent(
        tenant_id=project.tenant_id,
        verb="document.chunks.materialized",
        asset_kind="document",
        asset_id=document_id,
        project_id=project.id,
        payload={"downstream_policy": DOWNSTREAM_POLICY_IMMEDIATE},
    )

    request = projection_request_for_document_entities_event(db_session, event)

    assert request is not None
    assert request.asset_key == "entities"
    assert request.partition_key == str(document_id)
    assert request.include_upstream is False
    assert request.metadata[CONTEXT_TRIGGER_KIND] == PROJECTION_TRIGGER_EVENT
    assert request.metadata[CONTEXT_POLICY_MODE] == DOWNSTREAM_POLICY_IMMEDIATE
    assert request.metadata["ontology_projection_stage_order"] == list(
        DEFAULT_PROJECTION_STAGE_ORDER
    )
