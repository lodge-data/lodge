"""A table or document nobody set up for the Data Map records no blocked run.

Synced tables start unmapped and documents start without an extraction setup.
That is their normal state, not a broken projection, so the sensors stay quiet
for it. A contract with a real gap still records a blocked run.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from backend.modules.asset_graph.sensors.concrete import entities, tabular_ontology
from backend.modules.ontology.asset_contracts.document_scope import (
    UNCONFIGURED_DOCUMENT_REASON,
)
from backend.modules.ontology.asset_contracts.tabular import UNMAPPED_TABLE_REASON

REAL_GAP = "Entity type 'Athlete' has no identity contract."


def _contract(kind: str, *errors: str) -> SimpleNamespace:
    return SimpleNamespace(
        source_asset_kind=kind,
        mode="entities_only",
        blocking_errors=tuple(errors),
    )


def _event() -> SimpleNamespace:
    return SimpleNamespace(id=uuid.uuid4(), asset_id=uuid.uuid4(), payload={})


@pytest.fixture
def blocked(monkeypatch: pytest.MonkeyPatch) -> list[object]:
    recorded: list[object] = []

    def record(session, *, event, contract) -> None:
        recorded.append(contract)

    for module in (tabular_ontology, entities):
        monkeypatch.setattr(module, "should_dispatch_downstreams", lambda *a, **k: True)
        monkeypatch.setattr(module, "record_blocked_ontology_projection", record)
    monkeypatch.setattr(
        tabular_ontology, "resolve_projection_policy_for_event", lambda *a, **k: None
    )
    monkeypatch.setattr(
        tabular_ontology,
        "projection_requests_for_datatable_event",
        lambda *a, **k: ("projection",),
    )
    monkeypatch.setattr(entities.settings, "auto_extract_entities", True)
    monkeypatch.setattr(entities, "has_active_agent", lambda session: True)
    monkeypatch.setattr(
        entities, "projection_request_for_document_entities_event", lambda *a: "entities"
    )
    return recorded


def _table_sensor(monkeypatch: pytest.MonkeyPatch, contract: SimpleNamespace):
    monkeypatch.setattr(
        tabular_ontology, "compile_ontology_contract_for_event", lambda *a, **k: contract
    )
    return tabular_ontology.tabular_ontology_on_datatable_materialized(
        event=_event(), session=object()
    )


def _document_sensor(monkeypatch: pytest.MonkeyPatch, contract: SimpleNamespace):
    monkeypatch.setattr(entities, "compile_ontology_contract_for_event", lambda *a, **k: contract)
    return entities.document_downstreams_on_chunks_materialized(event=_event(), session=object())


def test_unmapped_table_records_nothing(
    monkeypatch: pytest.MonkeyPatch, blocked: list[object]
) -> None:
    assert _table_sensor(monkeypatch, _contract("datatable", UNMAPPED_TABLE_REASON)) == ()
    assert blocked == []


def test_table_with_a_real_gap_is_still_blocked(
    monkeypatch: pytest.MonkeyPatch, blocked: list[object]
) -> None:
    contract = _contract("datatable", UNMAPPED_TABLE_REASON, REAL_GAP)
    assert _table_sensor(monkeypatch, contract) == ()
    assert blocked == [contract]


def test_mapped_table_still_projects(
    monkeypatch: pytest.MonkeyPatch, blocked: list[object]
) -> None:
    assert _table_sensor(monkeypatch, _contract("datatable")) == ("projection",)
    assert blocked == []


def test_unconfigured_document_records_nothing_but_keeps_vectors(
    monkeypatch: pytest.MonkeyPatch, blocked: list[object]
) -> None:
    requests = _document_sensor(monkeypatch, _contract("document", UNCONFIGURED_DOCUMENT_REASON))
    assert [request.asset_key for request in requests] == ["document.vectors"]
    assert blocked == []


def test_document_with_a_real_gap_is_still_blocked(
    monkeypatch: pytest.MonkeyPatch, blocked: list[object]
) -> None:
    contract = _contract("document", REAL_GAP)
    requests = _document_sensor(monkeypatch, contract)
    assert [request.asset_key for request in requests] == ["document.vectors"]
    assert blocked == [contract]


def test_configured_document_still_extracts(
    monkeypatch: pytest.MonkeyPatch, blocked: list[object]
) -> None:
    requests = _document_sensor(monkeypatch, _contract("document"))
    assert requests[-1] == "entities"
    assert blocked == []
