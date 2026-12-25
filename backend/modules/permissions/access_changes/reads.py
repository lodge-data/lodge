"""How a change set reads to its callers: the change, its preview and the work it started.

A list read costs one query for all previews and one for all approval work,
and never carries the preview's "after" picture, which only spot checks read.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.models.access.change_sets import AccessChangeSet
from backend.modules.permissions.access_changes.input_sources import (
    MappingSource,
    approval_sentence,
)
from backend.modules.permissions.access_changes.language import (
    Names,
    describe_rule,
    load_names,
    outline_rule,
)
from backend.modules.permissions.access_changes.preview import with_severity
from backend.modules.permissions.data_access.rule_store import RuleError, parse_rule

_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
# Changes whose approval happened; a rejected change approved nothing.
_APPROVED = ("applied", "reverted")


def change_set_read(session: Session, row: AccessChangeSet) -> dict[str, Any]:
    return change_set_reads(session, [row])[0]


def change_set_reads(session: Session, rows: list[AccessChangeSet]) -> list[dict[str, Any]]:
    """Each change with its preview, read in one query and without the 'after' picture.

    The 'after' picture holds every record's requirement and is read only by
    spot checks, server-side.
    """
    previews = _previews(
        session,
        {row.project_id for row in rows},
        [row.preview_job_id for row in rows if row.preview_job_id],
    )
    applying = _applying(session, [row for row in rows if row.status == "applied"])
    names: dict[uuid.UUID, Names] = {}

    def names_for(project_id: uuid.UUID) -> Names:
        if project_id not in names:
            names[project_id] = load_names(session, project_id)
        return names[project_id]

    return [
        {
            "id": str(row.id),
            "project_id": str(row.project_id),
            "title": row.title,
            "summary": row.summary,
            "status": row.status,
            "operations": row.operations,
            "idempotency_key": row.idempotency_key,
            "requested_by_user_id": str(row.requested_by_user_id),
            "requested_via": row.requested_via,
            "input_request_id": str(row.input_request_id) if row.input_request_id else None,
            "preview": _reworded(row, previews.get(row.preview_job_id), names_for)
            if row.preview_job_id
            else None,
            "decided_by_user_id": str(row.decided_by_user_id) if row.decided_by_user_id else None,
            "decided_at": row.decided_at.isoformat() if row.decided_at else None,
            "decision_note": row.decision_note,
            "applied_result": row.applied_result,
            "finishing": bool(row.pending_cleanup),
            "applying": applying.get(row.id, []),
            "reverted_by_user_id": (
                str(row.reverted_by_user_id) if row.reverted_by_user_id else None
            ),
            "reverted_at": row.reverted_at.isoformat() if row.reverted_at else None,
            "created_at": row.created_at.isoformat(),
        }
        for row in rows
    ]


def _applying(session: Session, rows: list[AccessChangeSet]) -> dict[uuid.UUID, list[dict]]:
    """The work an approval started: reviewing what rules read, and reapplying rules.

    Each job carries its progress and start time, so the card shows "N of
    about M checked" and an estimate of the time left.
    """
    if not rows:
        return {}
    approvals = {
        approval: row.id
        for row in rows
        for approval in (row.applied_result or {}).get("input_approvals", [])
    }
    rules = [
        (row.id, rule_id, row.decided_at)
        for row in rows
        for rule_id in (row.applied_result or {}).get("changed_rule_ids", [])
    ]
    found: dict[uuid.UUID, list[dict]] = {}
    jobs = session.execute(
        text(
            "SELECT w.id, w.kind, w.status, w.processed, w.total, w.started_at, w.created_at, "
            "w.payload->>'approval_id' AS approval_id, w.rule_id, "
            "coalesce(r.name, ar.name) AS rule_name, a.source_kind, m.name AS mapping_name "
            "FROM access_work w "
            "LEFT JOIN access_input_approvals a ON a.id::text = w.payload->>'approval_id' "
            "LEFT JOIN access_rules ar ON ar.id = a.rule_id "
            "LEFT JOIN access_rules r ON r.id = w.rule_id "
            "LEFT JOIN tabular_ontology_mappings m ON m.id = a.mapping_id "
            "WHERE w.project_id = ANY(:projects) AND ("
            "(w.kind = 'input_approve' AND w.payload->>'approval_id' = ANY(:approvals)) "
            "OR (w.kind IN ('rule_apply', 'rule_remove') AND w.rule_id = ANY(:rules) "
            "AND w.created_at >= :since)) ORDER BY w.created_at, w.id"
        ),
        {
            "projects": list({row.project_id for row in rows}),
            "approvals": list(approvals),
            "rules": [uuid.UUID(rule_id) for _, rule_id, _ in rules],
            "since": min((decided for _, _, decided in rules if decided), default=_EPOCH),
        },
    ).mappings()
    rule_changes = defaultdict(list)
    for change_id, rule_id, decided in rules:
        rule_changes[rule_id].append((change_id, decided))
    for job in jobs:
        if job["approval_id"] in approvals:
            owners = [approvals[job["approval_id"]]]
        else:
            # A later change to the same rule starts its own jobs, so each job
            # belongs to the changes decided before it was queued.
            owners = [
                change
                for change, decided in rule_changes.get(str(job["rule_id"]), [])
                if decided is not None and job["created_at"] >= decided
            ]
        for owner in owners:
            found.setdefault(owner, []).append(
                {
                    "job_id": str(job["id"]),
                    "kind": job["kind"],
                    "status": job["status"],
                    "processed": job["processed"],
                    "total": job["total"],
                    "started_at": job["started_at"].isoformat() if job["started_at"] else None,
                    "rule_name": job["rule_name"],
                    "source_kind": job["source_kind"],
                    "mapping_name": job["mapping_name"],
                }
            )
    return found


def _drafted_definitions(row: AccessChangeSet) -> dict[str, dict[str, Any]]:
    """The rule definitions this change creates or rewrites, by rule id."""
    found: dict[str, dict[str, Any]] = {}
    for operation in row.operations:
        if operation.get("op") == "create_rule":
            rule_id = operation.get("id")
        elif operation.get("op") == "update_rule":
            rule_id = operation.get("rule_id")
        else:
            continue
        if rule_id and isinstance(operation.get("definition"), dict):
            found[str(rule_id)] = operation["definition"]
    return found


def _reworded(
    row: AccessChangeSet,
    preview: dict[str, Any] | None,
    names_for: Callable[[uuid.UUID], Names],
) -> dict[str, Any] | None:
    """The preview in today's words, with each warning's severity.

    A preview stores its sentences when it runs; rewording a decided change
    from its own definitions keeps older cards as readable as new ones. A
    pending change keeps its stored words: they name the keys and kinds the
    draft creates, which do not exist yet. A deleted rule, or one whose
    definition the change did not touch, keeps its stored words too. What an
    approved change's approval covered is reported, not advised on.
    """
    result = (preview or {}).get("result")
    if not result:
        return preview
    result = {
        **result,
        "warnings": [with_severity(warning) for warning in result.get("warnings", [])],
    }
    if row.status in _APPROVED and result.get("inputs"):
        result["inputs"] = [_approved_input(entry) for entry in result["inputs"]]
    definitions = _drafted_definitions(row) if row.status != "pending" else {}
    if not definitions or not result.get("rules"):
        return {**preview, "result": result}  # type: ignore[dict-item]
    # The preview lists everyone it reached, so a rule naming one person reads with their name.
    names = replace(
        names_for(row.project_id),
        people={person["ref"]: person["name"] for person in result.get("people", [])},
    )
    rules = []
    for entry in result["rules"]:
        definition = definitions.get(entry.get("id"))
        if definition is None or entry.get("change") == "deleted":
            rules.append(entry)
            continue
        try:
            rule = parse_rule(definition)
        except RuleError:
            # Drafted under rules this code no longer accepts: keep what it said then.
            rules.append(entry)
            continue
        reworded = {key: value for key, value in entry.items() if key != "outline"}
        reworded["description"] = describe_rule(rule, names)
        outline = outline_rule(rule, names)
        if outline is not None:
            reworded["outline"] = outline
        rules.append(reworded)
    return {**preview, "result": {**result, "rules": rules}}  # type: ignore[dict-item]


def _approved_input(entry: dict[str, Any]) -> dict[str, Any]:
    sources = [MappingSource.from_json(source) for source in entry.get("sources", [])]
    return {**entry, "message": approval_sentence(entry["name"], sources, approved=True)}


def _previews(
    session: Session, project_ids: set[uuid.UUID], job_ids: list[uuid.UUID]
) -> dict[uuid.UUID, dict[str, Any]]:
    if not job_ids:
        return {}
    rows = session.execute(
        text(
            "SELECT id, status, processed, total, error, result - 'after' AS result "
            "FROM access_work WHERE id = ANY(:ids) AND project_id = ANY(:projects) "
            "AND kind = 'rule_preview'"
        ),
        {"ids": job_ids, "projects": list(project_ids)},
    ).mappings()
    return {
        row["id"]: {
            "job_id": str(row["id"]),
            "status": row["status"],
            "processed": row["processed"],
            "total": row["total"],
            "error": row["error"] or (row["result"] or {}).get("error"),
            "result": row["result"] or None,
        }
        for row in rows
    }
