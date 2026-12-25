"""Plan multi-outcome identity actions from adjudication rows.

Split out of ``multi_outcome_import.py`` (move-only).
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session, col, select

from backend.models.knowledge.entity_resolution_decisions import (
    RESOLUTION_DECISION_PROPOSED,
    EntityResolutionDecision,
)
from backend.modules.ontology.identity_resolution.multi_outcome_import.types import (
    IDENTITY_FINAL_OUTCOMES,
    MultiOutcomeIdentityPlanResult,
)
from backend.modules.ontology.identity_resolution.review_actions import (
    MAX_REVIEW_ACTION_BATCH_ROWS,
)
from backend.modules.ontology.resolution.decisions import resolution_pair_key

#: In the note of every insufficient-context closure. Migration 0800 keys on it
#: to leave those closures unprotected, so the two strings must stay identical.
INSUFFICIENT_CONTEXT_NOTE_MARKER = (
    "finalized without protected cannot-link because evidence is insufficient"
)


def plan_multi_outcome_identity_actions(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    accepted_rows: list[dict[str, Any]],
    packet_decision_rows: list[dict[str, Any]],
    packet_pair_rows: list[dict[str, Any]],
    max_actions: int = MAX_REVIEW_ACTION_BATCH_ROWS,
) -> MultiOutcomeIdentityPlanResult:
    stats = _empty_plan_stats()
    actions: dict[uuid.UUID, dict[str, Any]] = {}
    errors: list[dict[str, Any]] = []
    capped = max(0, min(max_actions, MAX_REVIEW_ACTION_BATCH_ROWS))
    packet_by_id = {
        str(row.get("packet_id")): row
        for row in packet_decision_rows
        if row.get("packet_id") is not None
    }
    decision_lookup = _prefetch_proposed_decisions(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        rows=_decision_lookup_rows(
            accepted_rows=accepted_rows,
            packet_pair_rows=packet_pair_rows,
            packet_by_id=packet_by_id,
        ),
    )

    def add_action(
        row: dict[str, Any],
        *,
        packet_id: str | None = None,
        line: int | None = None,
    ) -> None:
        try:
            if len(actions) >= capped:
                stats["skipped_identity_action_limit"] += 1
                return
            outcome = _outcome(row)
            if outcome not in IDENTITY_FINAL_OUTCOMES:
                stats["skipped_missing_outcome"] += 1
                return
            pair_key = _pair_key(row)
            if pair_key is None:
                stats["skipped_missing_pair_key"] += 1
                return
            decision = _lookup_prefetched_decision(
                decision_lookup,
                pair_key=pair_key,
                entity_type=_entity_type(row),
            )
            if decision is None:
                stats["skipped_missing_proposed_decision"] += 1
                return
            try:
                action = _action_row(row, decision=decision, outcome=outcome, packet_id=packet_id)
            except ValueError as exc:
                if "has no live keeper endpoint" in str(exc):
                    stats["skipped_stale_live_endpoint"] += 1
                    return
                raise
            existing = actions.get(decision.id)
            if existing is not None:
                if existing["action"] != action["action"]:
                    errors.append(
                        {
                            "line": line,
                            "error": (
                                f"conflicting multi-outcome actions for decision {decision.id}: "
                                f"{existing['action']} vs {action['action']}"
                            ),
                        }
                    )
                else:
                    stats["skipped_duplicate_decision_action"] += 1
                return
            actions[decision.id] = action
            stats["planned"] += 1
            if outcome == "insufficient_context":
                stats["finalized_insufficient_context"] += 1
            stats[action["action"]] += 1
        except Exception as exc:
            errors.append({"line": line, "error": str(exc)})

    for line, row in enumerate(accepted_rows, 1):
        stats["accepted_rows"] += 1
        add_action(row, line=line)

    for line, row in enumerate(packet_pair_rows, 1):
        stats["packet_pair_rows"] += 1
        packet_id = str(row.get("component_packet_id") or row.get("packet_id") or "")
        packet = packet_by_id.get(packet_id)
        if packet is None:
            stats["skipped_packet_missing_decision"] += 1
            continue
        outcome = _outcome(packet)
        if outcome == "same_entity":
            stats["deferred_packet_same_entity"] += 1
            continue
        add_action({**row, **_packet_overlay(packet)}, packet_id=packet_id, line=line)

    return MultiOutcomeIdentityPlanResult(
        actions=list(actions.values()),
        stats=stats,
        errors=errors,
    )


def _decision_lookup_rows(
    *,
    accepted_rows: list[dict[str, Any]],
    packet_pair_rows: list[dict[str, Any]],
    packet_by_id: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    rows = list(accepted_rows)
    for row in packet_pair_rows:
        packet_id = str(row.get("component_packet_id") or row.get("packet_id") or "")
        packet = packet_by_id.get(packet_id)
        if packet is None:
            continue
        outcome = _outcome(packet)
        if outcome == "same_entity":
            continue
        rows.append({**row, **_packet_overlay(packet)})
    return rows


def _prefetch_proposed_decisions(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    rows: list[dict[str, Any]],
) -> dict[str, list[EntityResolutionDecision]]:
    pair_keys = sorted({key for row in rows if (key := _pair_key(row))})
    if not pair_keys:
        return {}
    lookup: dict[str, list[EntityResolutionDecision]] = {}
    for start in range(0, len(pair_keys), 5_000):
        chunk = pair_keys[start : start + 5_000]
        stmt = (
            select(EntityResolutionDecision)
            .where(col(EntityResolutionDecision.project_id) == project_id)
            .where(col(EntityResolutionDecision.tenant_id) == tenant_id)
            .where(col(EntityResolutionDecision.pair_key).in_(tuple(chunk)))
            .where(col(EntityResolutionDecision.status) == RESOLUTION_DECISION_PROPOSED)
        )
        for decision in session.exec(stmt):
            lookup.setdefault(decision.pair_key, []).append(decision)
    return lookup


def _lookup_prefetched_decision(
    lookup: dict[str, list[EntityResolutionDecision]],
    *,
    pair_key: str,
    entity_type: str | None,
) -> EntityResolutionDecision | None:
    matches = list(lookup.get(pair_key) or [])
    if entity_type:
        matches = [row for row in matches if row.entity_type_name == entity_type]
    if len(matches) > 1:
        raise ValueError(f"multiple proposed decisions found for pair_key {pair_key}")
    return matches[0] if matches else None


def _empty_plan_stats() -> dict[str, int]:
    return {
        "accepted_rows": 0,
        "packet_pair_rows": 0,
        "planned": 0,
        "accept_decision": 0,
        "reject_decision": 0,
        "skipped_missing_outcome": 0,
        "finalized_insufficient_context": 0,
        "skipped_missing_pair_key": 0,
        "skipped_missing_proposed_decision": 0,
        "skipped_duplicate_decision_action": 0,
        "skipped_identity_action_limit": 0,
        "skipped_packet_missing_decision": 0,
        "deferred_packet_same_entity": 0,
        "skipped_stale_live_endpoint": 0,
    }


def _outcome(row: dict[str, Any]) -> str:
    return str(row.get("outcome") or row.get("decision") or "").strip()


def _entity_type(row: dict[str, Any]) -> str | None:
    value = row.get("entity_type") or row.get("entity_type_name")
    return str(value) if value else None


def _pair_key(row: dict[str, Any]) -> str | None:
    value = row.get("pair_key")
    if value:
        return str(value)
    left_id = _side_entity_id(row, "left")
    right_id = _side_entity_id(row, "right")
    if left_id is None or right_id is None:
        return None
    return resolution_pair_key(left_id, right_id)


def _find_proposed_decision(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    pair_key: str,
    entity_type: str | None,
) -> EntityResolutionDecision | None:
    stmt = (
        select(EntityResolutionDecision)
        .where(col(EntityResolutionDecision.project_id) == project_id)
        .where(col(EntityResolutionDecision.tenant_id) == tenant_id)
        .where(col(EntityResolutionDecision.pair_key) == pair_key)
        .where(col(EntityResolutionDecision.status) == RESOLUTION_DECISION_PROPOSED)
        .limit(2)
    )
    if entity_type:
        stmt = stmt.where(col(EntityResolutionDecision.entity_type_name) == entity_type)
    matches = list(session.exec(stmt).all())
    if len(matches) > 1:
        raise ValueError(f"multiple proposed decisions found for pair_key {pair_key}")
    return matches[0] if matches else None


def _action_row(
    row: dict[str, Any],
    *,
    decision: EntityResolutionDecision,
    outcome: str,
    packet_id: str | None,
) -> dict[str, Any]:
    action = "accept_decision" if outcome == "same_entity" else "reject_decision"
    package_id = str(row.get("decision_id") or row.get("package_id") or packet_id or "m3")
    action_row: dict[str, Any] = {
        "package_id": package_id,
        "decision_id": str(decision.id),
        "action": action,
        "entity_type": decision.entity_type_name,
        "confidence": _confidence(row),
        "rationale": _rationale(row),
        "note": _note(row, outcome=outcome, packet_id=packet_id),
    }
    if action == "accept_decision":
        keeper = _keeper_entity_id(row, decision)
        if keeper is None:
            raise ValueError(f"decision {decision.id} has no live keeper endpoint")
        action_row["keeper_entity_id"] = str(keeper)
    else:
        if outcome == "insufficient_context":
            # Too sparse to call them different: close the pair without a
            # cannot-link (``finalize_insufficient_context``).
            action_row["insufficient_context"] = True
            action_row["note"] = action_row["note"] + "; " + INSUFFICIENT_CONTEXT_NOTE_MARKER
    return action_row


def _keeper_entity_id(row: dict[str, Any], decision: EntityResolutionDecision) -> uuid.UUID | None:
    for key in ("keeper_entity_id", "canonical_keeper_entity_id"):
        value = row.get(key)
        if value:
            keeper = uuid.UUID(str(value))
            if keeper in {decision.source_entity_id, decision.candidate_entity_id}:
                return keeper
    endpoints = [decision.source_entity_id, decision.candidate_entity_id]
    if endpoints[0] is None or endpoints[1] is None:
        return endpoints[0] or endpoints[1]
    left_id = _side_entity_id(row, "left")
    right_id = _side_entity_id(row, "right")
    if left_id in set(endpoints) and right_id in set(endpoints):
        left_mentions = _side_mention_count(row, "left")
        right_mentions = _side_mention_count(row, "right")
        if right_mentions > left_mentions:
            return right_id
        return left_id
    return endpoints[0]


def _side_entity_id(row: dict[str, Any], side: str) -> uuid.UUID | None:
    explicit = row.get(f"{side}_entity_id")
    if explicit:
        return uuid.UUID(str(explicit))
    nested = _dict_field(row, side)
    value = nested.get("id")
    return uuid.UUID(str(value)) if value else None


def _side_mention_count(row: dict[str, Any], side: str) -> int:
    nested = _dict_field(row, side)
    value = nested.get("mention_count")
    return int(value) if isinstance(value, int) and value >= 0 else 0


def _packet_overlay(packet: dict[str, Any]) -> dict[str, Any]:
    return {
        "outcome": packet.get("outcome"),
        "confidence": packet.get("confidence"),
        "specialization_direction": packet.get("specialization_direction"),
        "rationale": packet.get("rationale"),
        "judge_votes": packet.get("judge_votes"),
        "source": packet.get("source"),
        "decision_id": f"packet:{packet.get('decision_id') or packet.get('packet_id')}",
    }


def _confidence(row: dict[str, Any]) -> float | None:
    value = row.get("confidence")
    if isinstance(value, int | float):
        return max(0.0, min(1.0, float(value)))
    if value == "high":
        return 0.95
    if value == "medium":
        return 0.85
    if isinstance(row.get("m3_score"), int | float):
        return max(0.0, min(1.0, float(row["m3_score"])))
    return None


def _rationale(row: dict[str, Any]) -> str:
    rationale = str(row.get("rationale") or "")
    if rationale:
        return rationale[:2000]
    votes = _dict_field(row, "judge_votes")
    pieces = [
        str(vote.get("rationale"))
        for vote in votes.values()
        if isinstance(vote, dict) and vote.get("rationale")
    ]
    return " | ".join(pieces)[:2000]


def _dict_field(row: dict[str, Any], key: str) -> dict[str, Any]:
    value = row.get(key)
    return dict(value) if isinstance(value, dict) else {}


def _note(row: dict[str, Any], *, outcome: str, packet_id: str | None) -> str:
    pieces = [f"multi_outcome={outcome}"]
    if packet_id:
        pieces.append(f"packet_id={packet_id}")
    if row.get("policy_version"):
        pieces.append(f"policy={row['policy_version']}")
    rationale = _rationale(row)
    if rationale:
        pieces.append(rationale)
    return "; ".join(pieces)[:2000]
