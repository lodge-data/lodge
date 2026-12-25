"""Validate committed graph-repair results before a worker retry."""

from __future__ import annotations

import uuid

from sqlmodel import Session

from backend.models.knowledge.identity_resolution import EntityGraphRevision, EntityResolutionRun
from backend.modules.ontology.resolution.branch_resolution_rebase import (
    BRANCH_REBASE_JOB_KIND,
    BRANCH_REBASE_SOURCE_KIND,
    REBASED_ONTO_METADATA_KEY,
)
from backend.modules.ontology.resolution.decision_errors import InvalidResolutionDecisionError


def has_committed_repair(session: Session, run: EntityResolutionRun) -> bool:
    """Reuse a durable result only when its activated revision proves the request.

    A later revision may supersede this result. Recovery finalizes the original
    operation's status; it must not replay its verdicts or reactivate its graph.
    """
    metadata = run.metadata_json or {}
    requested = metadata.get("requested") or {}
    kind = str(requested.get("job_kind") or "")
    # Each job kind's receipt group, and the source kind of the revision it activates.
    group, source_kind = {
        "decision_repair": ("repair", "operator_repair"),
        "decision_repair_batch": ("repair", "operator_repair"),
        "decision_restore": ("restore", "operator_repair"),
        "decision_restore_batch": ("restore", "operator_repair"),
        "decision_adjudication_batch": ("adjudication", "operator_repair"),
        BRANCH_REBASE_JOB_KIND: ("rebase", BRANCH_REBASE_SOURCE_KIND),
    }.get(kind, (None, None))
    receipt = metadata.get(group) if group else None
    if not isinstance(receipt, dict) or receipt.get("state") != "completed":
        return False
    try:
        revision_id = uuid.UUID(str(receipt["revision_id"]))
        revision = session.get(EntityGraphRevision, revision_id)
        if (
            revision is None
            or revision.tenant_id != run.tenant_id
            or revision.project_id != run.project_id
            or revision.project_branch_id != run.project_branch_id
            or revision.revision_number != receipt.get("revision_number")
            or revision.activated_at is None
            or revision.source_kind != source_kind
        ):
            raise ValueError("revision does not prove this repair scope")
        proof = revision.metadata_json or {}
        if kind == "decision_adjudication_batch":
            for verdict in ("accept", "reject"):
                expected = {str(uuid.UUID(str(x))) for x in requested[f"{verdict}_decision_ids"]}
                actual = set(proof[f"{verdict}ed_decision_ids"])
                if actual != expected:
                    raise ValueError("revision verdicts differ from the request")
        elif kind in ("decision_repair_batch", "decision_restore_batch"):
            expected = {str(uuid.UUID(str(x))) for x in requested["decision_ids"]}
            field = "corrected_decision_ids" if group == "repair" else "restored_decision_ids"
            if set(proof[field]) != expected:
                raise ValueError("revision decisions differ from the request")
        elif group == "rebase":
            onto = REBASED_ONTO_METADATA_KEY
            if str(proof[onto]) != receipt[onto]:
                raise ValueError("revision base differs from the rebase result")
        elif str(proof["corrected_decision_id"]) != str(requested["decision_id"]):
            raise ValueError("revision decision differs from the request")
    except (KeyError, TypeError, ValueError) as exc:
        raise InvalidResolutionDecisionError(
            "committed repair result cannot be verified; no decisions were replayed"
        ) from exc
    return True
