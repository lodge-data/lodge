"""Stored access changes and live views reach the caller exactly as they were stored."""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from backend.api.admin_access.change_set_schemas import AccessChange, AccessChangePreview
from backend.api.admin_access.who_sees_what_schemas import WhoSeesWhatJob
from backend.tests.support.wire_shape import assert_wire_unchanged

pytestmark = pytest.mark.unit

GROUP = {
    "key": "entity:athlete",
    "asset_kind": "entity",
    "entity_type": "athlete",
    "singular": "athlete",
    "plural": "athletes",
    "total": 3,
}
PREVIEW: dict[str, Any] = {
    "kind": "change_set_preview",
    "inputs": [
        {
            "rule": str(uuid.uuid4()),
            "name": "Coaches",
            "sources": [
                {
                    "mapping_id": str(uuid.uuid4()),
                    "name": "Roster",
                    "relationship_types": ["manages"],
                    "materialization_id": None,
                }
            ],
            "message": "Approving also approves the records.",
        }
    ],
    "change_set_id": str(uuid.uuid4()),
    "groups": [GROUP],
    "people": [
        {
            "ref": "guest:g1",
            "kind": "guest",
            "principal_id": "g1",
            "name": "Guest",
            "email": None,
            "role": "Guest",
            "administrator": False,
            "changed": True,
            "groups": {
                "entity:athlete": {
                    "total": 3,
                    "before": 3,
                    "after": 0,
                    "gained": [],
                    "lost": ["a", "b", "c"],
                    "after_digest": "e3b0c44298fc1c14",
                }
            },
        }
    ],
    "rules": [
        {
            "id": str(uuid.uuid4()),
            "name": "Athletes",
            "change": "created",
            "enabled": True,
            "description": "Only people who hold a key can open athletes.",
            "outline": {"heading": "Athletes open to:", "items": ["one", "two"]},
            "records_matched": 3,
            "records_closed": 0,
        },
        {
            "id": str(uuid.uuid4()),
            "name": "Coaches",
            "change": "deleted",
            "enabled": False,
            "description": "People linked to a record get a key.",
        },
    ],
    "warnings": [
        {
            "code": "loses_everything",
            "ref": "guest:g1",
            "group": "entity:athlete",
            "message": "Guest will no longer see any athletes.",
            "severity": "serious",
        }
    ],
    "new_keys": 0,
}


def _change(result: dict[str, Any] | None, **fields: Any) -> dict[str, Any]:
    return {
        "id": str(uuid.uuid4()),
        "project_id": str(uuid.uuid4()),
        "title": "Coach access",
        "summary": "",
        "status": "applied",
        "operations": [
            {"op": "delete_rule", "rule_id": str(uuid.uuid4())},
            {"op": "create_rule", "name": "R", "enabled": True, "definition": {"a": [1, 0.5]}},
        ],
        "idempotency_key": None,
        "requested_by_user_id": str(uuid.uuid4()),
        "requested_via": "mcp",
        "input_request_id": None,
        "preview": {
            "job_id": str(uuid.uuid4()),
            "status": "succeeded",
            "processed": 3,
            "total": None,
            "error": None,
            "result": result,
        },
        "decided_by_user_id": str(uuid.uuid4()),
        "decided_at": "2026-07-01T10:00:00.120000+00:00",
        "decision_note": None,
        "applied_result": None,
        "finishing": False,
        "applying": [],
        "reverted_by_user_id": None,
        "reverted_at": None,
        "created_at": "2026-07-01T09:00:00+00:00",
        **fields,
    }


@pytest.mark.parametrize(
    "result",
    [
        PREVIEW,
        {name: value for name, value in PREVIEW.items() if name != "inputs"},
        {name: value for name, value in PREVIEW.items() if name != "new_keys"},
        {**PREVIEW, "from_a_newer_version": {"kept": None}},
        {"kind": "change_set_preview", "error": "This change no longer exists.", "warnings": []},
        {"cancelled": True, "warnings": []},
        None,
    ],
    ids=["whole", "no_inputs", "missing_field", "extra_field", "error", "cancelled", "pending"],
)
def test_every_stored_preview_is_served_unchanged(result):
    assert_wire_unchanged(AccessChange, _change(result))


def test_sparse_models_publish_their_fields():
    schema = AccessChangePreview.model_json_schema(mode="serialization")
    assert {"groups", "people", "rules", "warnings", "error"} <= set(schema["properties"])
    assert "required" not in schema


def test_what_approval_did_is_served_unchanged():
    applied = {
        "input_approvals": [str(uuid.uuid4())],
        "changed_rule_ids": [],
        "deferred": [{"op": "delete_key", "dimension_id": "d", "key_id": "k"}],
        "cleanup_left": [{"op": "delete_key", "id": "k", "in_use": False, "message": "Kept."}],
    }
    job = {
        "job_id": str(uuid.uuid4()),
        "kind": "input_approve",
        "status": "queued",
        "processed": 0,
        "total": None,
        "started_at": None,
        "rule_name": None,
        "source_kind": "existing",
        "mapping_name": None,
    }
    started = {**job, "started_at": "2026-07-01T10:00:01+00:00"}
    assert_wire_unchanged(
        AccessChange, _change(None, applied_result=applied, applying=[job, started])
    )


BASE = {"kind": "who_sees_what", "groups": [GROUP], "rules_applying": 0, "records_on_hold": 0}
LINE = {"name": "Theo", "can_open": True, "reason": "Theo manages this athlete"}


@pytest.mark.parametrize(
    "result",
    [
        None,
        {"cancelled": True},
        {**BASE, "view": "person", "person": None, "records": []},
        {
            **BASE,
            "view": "person",
            "person": {"name": "Theo", "role": None},
            "records": [{**LINE, "id": "a", "group": "entity:athlete"}],
        },
        {**BASE, "view": "record", "record": None, "people": []},
        {
            **BASE,
            "view": "record",
            "record": {"id": "a", "name": "Athlete 1", "group": "entity:athlete"},
            "people": [{**LINE, "ref": "user:t", "role": None}],
        },
        {
            **BASE,
            "view": "summary",
            "people": [
                {
                    "ref": "user:t",
                    "kind": "user",
                    "principal_id": "t",
                    "name": "Theo",
                    "email": None,
                    "role": None,
                    "administrator": False,
                    "groups": {
                        "entity:athlete": {"total": 3, "count": 1},
                        "entity:coach": {
                            "total": 1,
                            "count": 0,
                            "matches_preview": True,
                            "preview_count": None,
                        },
                    },
                }
            ],
            "warnings": [],
        },
        {
            "decision": "hidden",
            "record": {"id": "a", "kind": "entity"},
            "contributions": [{"allows": False}],
        },
    ],
    ids=[
        "running",
        "cancelled",
        "no_person",
        "person",
        "no_record",
        "record",
        "summary",
        "access_check_job",
    ],
)
def test_every_live_view_is_served_unchanged(result):
    job = {"job_id": str(uuid.uuid4()), "status": "succeeded", "error": None, "result": result}
    assert_wire_unchanged(WhoSeesWhatJob, job)
