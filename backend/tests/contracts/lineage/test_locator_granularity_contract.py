"""Locator-granularity guards for lineage emitter call sites.

The lineage emitter manifest tells reviewers what each low-level
emitter promises about locator precision. This test cross-checks that
promise against the AST call site for ``record_edge`` emitters: when a
manifest entry claims row/span/cell/node-level precision, the call must
pass ``locator`` or ``downstream_locator`` directly, or be listed as a
known gap.
"""

from __future__ import annotations

import ast
import inspect

import pytest

from backend.modules.assets import AssetKind
from backend.modules.lineage.capabilities import all_lineage_capabilities
from backend.modules.lineage.emitter_manifest import (
    LINEAGE_EMITTER_MANIFEST,
    EmitterCallKind,
)
from backend.modules.locators_validation import (
    LocatorValidationError,
    explicit_locator_kinds,
    validate_asset_locator,
)
from backend.tests.contracts.lineage.test_lineage_emitter_manifest_contract import (
    _kw_value,
    _scan_call_sites,
)

pytestmark = pytest.mark.unit

_GRANULAR_TERMS = frozenset(
    {
        "cell",
        "chart",
        "chunk",
        "claim",
        "citation",
        "dataset",
        "filter",
        "locator",
        "node",
        "pin",
        "row",
        "selection",
        "sheet",
        "span",
        "transaction",
    }
)

_ASSET_LEVEL_PHRASES = frozenset(
    {
        "uploaded code bundle file to the model whose version it became",
        "connector root",
        "conversation-level chat attachment to materialized asset",
        "document-level",
        "governed source asset to independent copy",
        "fallback output asset materialization",
        "agent source refs to generated target",
        "input asset to output asset",
        "input asset to transform node",
        "network graph projection materialization",
        "new document materialization",
        "output asset materialization",
        "operation run to produced action function table",
        "publication parent edge",
        "sql ctas input to output datatable",
        "source asset to publication",
        "source datatable to bi dashboard workspace",
        "source datatable to spreadsheet workspace",
        "source datatable to workspace",
        "source document to authored workspace",
        "source document to edited document",
        "source document to workspace",
        "source workbook file to spreadsheet workspace",
        "source mapping to workspace",
        "source file to registered video asset",
        "registered video to its time-addressed workspace",
        "uploaded code bundle file to the model whose version it became",
        "source transform to copied pipeline transform",
        "backfilled document to entity lineage",
        "datatable metadata refresh",
        "ingested datatable materialization",
        "datatable to ontology mapping materialization",
        "transform node to output asset",
        "transform output datatable",
        "whole document derivative edge",
        "workflow materialization event for datatable",
        "workflow materialization reference to datatable",
    }
)

# These manifest entries promise granular locators but the current call
# site does not pass ``locator`` / ``downstream_locator`` explicitly.
# Keeping the list exact makes the suite a ratchet: fixing a gap removes
# a row; adding a new gap fails this test.
_KNOWN_GRANULAR_RECORD_EDGE_GAPS = frozenset()


def _manifest_by_site_id():
    return {entry.site_id: entry for entry in LINEAGE_EMITTER_MANIFEST}


def _is_granular_contract(text: str) -> bool:
    contract = text.lower()
    if any(phrase in contract for phrase in _ASSET_LEVEL_PHRASES):
        return False
    return any(term in contract for term in _GRANULAR_TERMS)


def _keyword_is_not_literal_none(node: ast.Call, keyword: str) -> bool:
    value = _kw_value(node, keyword)
    if value is None:
        return False
    return not (isinstance(value, ast.Constant) and value.value is None)


def test_locator_manifest_entries_are_classified() -> None:
    unclassified = [
        entry
        for entry in LINEAGE_EMITTER_MANIFEST
        if not _is_granular_contract(entry.locator_contract)
        and not any(phrase in entry.locator_contract.lower() for phrase in _ASSET_LEVEL_PHRASES)
    ]

    assert not unclassified, (
        "Every lineage locator_contract must read as either granular or asset-level. "
        f"Unclassified: {[(entry.site_id, entry.locator_contract) for entry in unclassified]}"
    )


def test_asset_locator_coverage_is_explicit_and_complete() -> None:
    source = inspect.getsource(explicit_locator_kinds)
    assert "frozenset(AssetKind)" not in source, (
        "explicit_locator_kinds() must return a hand-maintained registry, not the AssetKind "
        "enum wholesale. New asset kinds must consciously add a locator grammar."
    )
    assert explicit_locator_kinds() == frozenset(AssetKind)

    for kind in AssetKind:
        with pytest.raises(LocatorValidationError, match="unsupported field"):
            validate_asset_locator(kind, {"__contract_probe__": "must_not_be_generic"})


def test_lineage_capability_asset_kinds_have_explicit_locator_grammars() -> None:
    explicit = explicit_locator_kinds()
    missing: dict[str, set[str]] = {}

    for capability in all_lineage_capabilities():
        uncovered = {kind.value for kind in capability.related_asset_kinds if kind not in explicit}
        if uncovered:
            missing[capability.key] = uncovered

    assert not missing, (
        "Every asset kind named by a lineage surface must have an explicit locator grammar. "
        f"Missing by capability: {missing}"
    )


def test_granular_record_edge_emitters_pass_locator_keywords_or_are_tracked() -> None:
    manifest = _manifest_by_site_id()
    missing: set[str] = set()

    for call in _scan_call_sites():
        entry = manifest.get(call.site_id)
        if entry is None or entry.call_kind != EmitterCallKind.RECORD_EDGE:
            continue
        if not _is_granular_contract(entry.locator_contract):
            continue
        has_locator = _keyword_is_not_literal_none(
            call.node,
            "locator",
        ) or _keyword_is_not_literal_none(call.node, "downstream_locator")
        if not has_locator:
            missing.add(entry.site_id)

    assert missing == _KNOWN_GRANULAR_RECORD_EDGE_GAPS, (
        "Granular record_edge emitters must pass locator/downstream_locator, or be tracked "
        "as an explicit gap. Remove fixed sites from _KNOWN_GRANULAR_RECORD_EDGE_GAPS; "
        f"new untracked gaps: {sorted(missing - _KNOWN_GRANULAR_RECORD_EDGE_GAPS)}; "
        f"fixed tracked gaps: {sorted(_KNOWN_GRANULAR_RECORD_EDGE_GAPS - missing)}"
    )


def test_record_edge_emitter_locator_posture_matches_call_site() -> None:
    manifest = _manifest_by_site_id()
    locator_without_contract: set[str] = set()
    missing_asset_level_contract: set[str] = set()

    for call in _scan_call_sites():
        entry = manifest.get(call.site_id)
        if entry is None or entry.call_kind != EmitterCallKind.RECORD_EDGE:
            continue
        has_locator = _keyword_is_not_literal_none(
            call.node,
            "locator",
        ) or _keyword_is_not_literal_none(call.node, "downstream_locator")
        contract = entry.locator_contract.lower()
        is_asset_level = any(phrase in contract for phrase in _ASSET_LEVEL_PHRASES)
        if has_locator and "locator" not in contract and not _is_granular_contract(contract):
            locator_without_contract.add(entry.site_id)
        if not has_locator and not is_asset_level:
            missing_asset_level_contract.add(entry.site_id)

    assert not locator_without_contract, (
        "record_edge calls that pass locator/downstream_locator must say so in their manifest "
        f"locator_contract. Missing: {sorted(locator_without_contract)}"
    )
    assert not missing_asset_level_contract, (
        "record_edge calls without locator keywords must be explicitly classified as asset-level. "
        f"Missing: {sorted(missing_asset_level_contract)}"
    )


def test_workflow_automation_record_edge_emitters_must_have_locator_contracts() -> None:
    manifest = _manifest_by_site_id()
    missing: set[str] = set()
    vague: set[str] = set()

    for call in _scan_call_sites():
        entry = manifest.get(call.site_id)
        if (
            entry is None
            or entry.call_kind != EmitterCallKind.RECORD_EDGE
            or entry.surface_id != "workflow_automation"
        ):
            continue
        if "locator" not in entry.locator_contract.lower():
            vague.add(entry.site_id)
            continue
        has_locator = _keyword_is_not_literal_none(
            call.node,
            "locator",
        ) or _keyword_is_not_literal_none(call.node, "downstream_locator")
        if not has_locator:
            missing.add(entry.site_id)

    assert not vague, (
        "Pipeline lineage contracts must explicitly name the workflow locator "
        f"they emit. Vague contracts: {sorted(vague)}"
    )
    assert not missing, (
        "Pipeline record_edge emitters must pass locator/downstream_locator. "
        f"Missing locator keywords: {sorted(missing)}"
    )
