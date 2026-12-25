"""The flip's set-based audit writes the rows the per-change path writes.

``bind_change_provenance_many`` and ``emit_merge_events_many`` replace a loop of
``bind_branch_merge_change_provenance`` and ``emit_main_merge_event``. Both
paths run over the same commit entries, each in a savepoint, and their
provenance operations, domain events, operational-map outbox rows and bound
provenance operation must be equal but for generated ids and timestamps.
A merge started by an API key carries ``requested_via`` into every one of them.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.modules.project_branches.branches import latest_branch_commit
from backend.modules.project_branches.commit_tree import commit_tree
from backend.modules.project_branches.merge_entries import MergeCommitEntry
from backend.modules.project_branches.merge_events import emit_main_merge_event
from backend.modules.project_branches.merge_layered_audit import (
    bind_change_provenance_many,
    emit_merge_events_many,
    record_manifest_operation,
)
from backend.modules.project_branches.merge_provenance import (
    bind_branch_merge_change_provenance,
)
from backend.tests.support.layered_merge_fixture import build_layered_merge_fixture, claim_merge

pytestmark = pytest.mark.integration

_GENERATED = {"id", "created_at", "updated_at", "emitted_at", "domain_event_id", "recorded_at"}


def _rows(session: Session, sql: str, params: dict[str, Any]) -> list[str]:
    return sorted(
        json.dumps(
            {k: v for k, v in dict(row._mapping).items() if k not in _GENERATED},
            default=str,
            sort_keys=True,
        )
        for row in session.execute(text(sql), params)
    )


def _written(session: Session, run_id: Any, branch_id: Any) -> dict[str, Any]:
    params = {"run": run_id, "branch": str(branch_id)}
    bound = session.execute(
        text(
            "SELECT op.asset_kind, op.asset_id FROM asset_provenance_operations op "
            "WHERE op.id::text = current_setting('lodge.provenance_operation_id', true)"
        )
    ).one_or_none()
    return {
        "operations": _rows(
            session, "SELECT * FROM asset_provenance_operations WHERE run_id = :run", params
        ),
        "events": _rows(
            session,
            "SELECT * FROM domain_events WHERE verb = 'asset.branch_merged' "
            "AND payload->>'branch_id' = :branch",
            params,
        ),
        "outbox": _rows(
            session,
            "SELECT outbox.* FROM operational_map_events outbox JOIN domain_events event "
            "ON event.id = outbox.domain_event_id WHERE event.verb = 'asset.branch_merged' "
            "AND event.payload->>'branch_id' = :branch",
            params,
        ),
        "bound": None if bound is None else (bound[0], str(bound[1])),
    }


_VIA = {
    "channel": "api_key",
    "api_key_id": "00000000-0000-4000-8000-00000000abcd",
    "principal_kind": "user",
    "principal_id": "00000000-0000-4000-8000-00000000dcba",
}


@pytest.mark.parametrize("requested_via", [None, _VIA], ids=["session", "api_key"])
def test_set_based_audit_writes_the_per_change_rows(
    db_session: Session, project: Project, requested_via: dict[str, str] | None
) -> None:
    fixture = build_layered_merge_fixture(db_session, project)
    run = claim_merge(db_session, fixture)
    if requested_via is not None:
        run.report = {**(run.report or {}), "requested_via": requested_via}
    branch = fixture.branch
    commit = latest_branch_commit(db_session, branch)
    assert commit is not None
    changes = [
        MergeCommitEntry(
            entry.id,
            entry.resource_kind,
            entry.resource_id,
            entry.logical_resource_id,
            entry.display_name,
            entry.change_type,
            entry.fingerprint,
        )
        for entry in commit_tree(db_session, commit)
    ]
    graph = [change for change in changes if change.resource_kind in {"entity", "relationship"}]
    assert graph
    db_session.info["allow_project_branch_promotion"] = True

    per_change = db_session.begin_nested()
    targets = {
        bind_branch_merge_change_provenance(db_session, branch, run, commit, change)
        for change in graph
    }
    for change in changes:
        emit_main_merge_event(db_session, branch, run, commit, change)
    db_session.flush()
    expected = _written(db_session, run.id, branch.id)
    per_change.rollback()
    assert _written(db_session, run.id, branch.id)["operations"] == []

    set_based = db_session.begin_nested()
    assert bind_change_provenance_many(db_session, branch, run, commit, graph) == targets
    emit_merge_events_many(db_session, branch, run, commit, changes)
    db_session.flush()
    actual = _written(db_session, run.id, branch.id)
    set_based.rollback()

    assert len(expected["operations"]) == len(graph)
    assert len(expected["events"]) == len(changes)
    assert actual == expected
    carried = [
        json.loads(row)["metadata_json"].get("requested_via") for row in expected["operations"]
    ] + [json.loads(row)["payload"].get("requested_via") for row in expected["events"]]
    assert carried == [requested_via] * len(carried)

    manifest = db_session.begin_nested()
    record_manifest_operation(
        db_session, branch=branch, run=run, commit=commit, entity_count=1, relationship_count=0
    )
    db_session.flush()
    (metadata,) = db_session.execute(
        text(
            "SELECT metadata_json FROM asset_provenance_operations "
            "WHERE run_id = :run AND asset_kind = 'project_branch'"
        ),
        {"run": run.id},
    ).one()
    manifest.rollback()
    assert metadata.get("requested_via") == requested_via
