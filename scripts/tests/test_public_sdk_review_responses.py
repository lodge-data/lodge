"""Decode actual review wire alternatives without losing data or accepting false receipts."""

import copy
import importlib
import json
import os
from datetime import datetime
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[2]
WIRE = json.loads((Path(__file__).parent / "fixtures/resolution-review-wire.json").read_text())
ACTIONS = ["accept", "reject"] + (
    ["specialize"] if os.environ.get("LODGE_SDK_REVIEW_PROOF") else []
)


def _normalize(value):
    if isinstance(value, dict):
        return {key: _normalize(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_normalize(item) for item in value]
    if isinstance(value, str) and value.startswith("2026-01-01T"):
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    return value


def _decode(monkeypatch, action, payload):
    generated = os.environ.get("LODGE_SDK_REVIEW_PROOF") or ROOT / "sdks/generated/python"
    monkeypatch.syspath_prepend(str(generated))
    from lodge_api_client import Client

    endpoint = importlib.import_module(
        f"lodge_api_client.api.resolution.{action}_resolution_decision"
    )
    return endpoint._parse_response(
        client=Client(base_url="https://sdk.invalid"), response=httpx.Response(200, json=payload)
    )


@pytest.mark.parametrize("action", ACTIONS)
def test_review_wire_complete_normal_and_committed_receipt_roundtrip(monkeypatch, action):
    for payload in (WIRE[action], WIRE["receipt"] | {"action": action}):
        result = _decode(monkeypatch, action, payload)
        assert _normalize(result.to_dict()) == _normalize(payload)


@pytest.mark.parametrize("action", ACTIONS)
@pytest.mark.parametrize(
    "change",
    [
        {"type": None},
        {"type": "unknown"},
        {"results_withheld": False},
        {"results_withheld": 1},
        {"results_withheld": "true"},
        {"decision_id": 42},
        {"action": "unknown"},
        {"keeper_entity_id": "00000000-0000-4000-8000-000000000002"},
    ],
)
def test_review_wire_rejects_malformed_or_ambiguous_receipts(monkeypatch, action, change):
    with pytest.raises((TypeError, ValueError, AttributeError, KeyError)):
        _decode(monkeypatch, action, WIRE["receipt"] | change)


@pytest.mark.parametrize("action", ACTIONS)
def test_review_wire_rejects_missing_tags_and_malformed_normal_results(monkeypatch, action):
    payload = copy.deepcopy(WIRE[action])
    del payload["type"]
    with pytest.raises((TypeError, ValueError, AttributeError, KeyError)):
        _decode(monkeypatch, action, payload)
    payload = copy.deepcopy(WIRE[action])
    del payload["id" if action == "reject" else "decision"]
    with pytest.raises((TypeError, ValueError, AttributeError, KeyError)):
        _decode(monkeypatch, action, payload)


@pytest.mark.parametrize(
    "field,value", [("candidate_entity_id", 42), ("predicted_confidence", "bad")]
)
def test_review_wire_nullable_scalars_keep_their_declared_types(monkeypatch, field, value):
    with pytest.raises((TypeError, ValueError, AttributeError, KeyError)):
        _decode(monkeypatch, "reject", WIRE["reject"] | {field: value})


def test_review_wire_preserves_explicit_optional_and_required_nulls(monkeypatch):
    payload = WIRE["reject"] | dict.fromkeys(
        ["candidate_id", "evidence", "score", "candidate_entity_id", "predicted_confidence"]
    )
    assert _normalize(_decode(monkeypatch, "reject", payload).to_dict()) == _normalize(payload)


def test_review_wire_keeps_non_null_nullable_scalars_dates_and_objects(monkeypatch):
    payload = WIRE["reject"] | {
        "candidate_entity_id": "00000000-0000-4000-8000-000000000002",
        "score": 0.87,
        "evidence": {"observations": ["complete source value"]},
        "decided_at": "2026-01-01T00:00:00.000Z",
    }
    assert _normalize(_decode(monkeypatch, "reject", payload).to_dict()) == _normalize(payload)
