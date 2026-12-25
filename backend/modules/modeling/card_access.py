"""Model cards preserve the floors of every lifecycle value they quote."""

from __future__ import annotations

import uuid
from functools import partial
from typing import Any

from fastapi import HTTPException
from sqlmodel import Session

from backend.models.modeling.lifecycle import ModelRun, ModelVersion
from backend.modules.modeling.history_admission import partition_history
from backend.modules.modeling.snapshot_access import require_run, require_version


def require_card(
    session: Session, revision, *, operation="read", withhold_unverifiable: bool = False
) -> dict[str, set[str]]:
    """Verify every lifecycle value the card quotes; return the IDs withheld from a reader.

    Only a read may withhold entries whose original inputs no longer verify.
    Exports always require every quoted entry.
    """
    evidence = revision.evidence_snapshot
    if not isinstance(evidence, dict) or evidence.get("schema") != "lodge.model-card-evidence.v1":
        raise HTTPException(
            409,
            {
                "code": "model_access_evidence_missing",
                "message": "Recreate this card from reviewed model content",
            },
        )
    targets: tuple[tuple[str, Any, Any], ...] = (
        ("runs", ModelRun, require_run),
        ("versions", ModelVersion, require_version),
    )
    withheld: dict[str, set[str]] = {}
    for name, model, guard in targets:
        rows = []
        for ref in evidence.get(name, ()):
            row = session.get(model, uuid.UUID(ref["id"]))
            if (
                row is None
                or row.model_id != revision.model_id
                or row.project_id != revision.project_id
            ):
                raise HTTPException(409, "The card's original model evidence is unavailable")
            rows.append(row)
        require = partial(_guard, guard=guard, operation=operation)
        if withhold_unverifiable:
            unverifiable = partition_history(session, rows, require).withheld
            withheld[name] = {str(row.id) for row in unverifiable}
        else:
            for row in rows:
                require(session, row)
    return withheld


def readable_card_evidence(session: Session, revision) -> dict[str, Any]:
    """The card's evidence without quoted entries whose original inputs no longer verify.

    A withheld entry is removed from what the reader sees and counted, never shown.
    """
    withheld = require_card(session, revision, withhold_unverifiable=True)
    evidence = revision.evidence_snapshot
    if not any(withheld.values()):
        return evidence
    counts = dict(evidence.get("withheld") or {})
    redacted = dict(evidence)
    for name, ids in withheld.items():
        redacted[name] = [ref for ref in evidence.get(name, ()) if ref["id"] not in ids]
        counts[name] = counts.get(name, 0) + len(ids)
    redacted["withheld"] = counts
    return redacted


def _guard(session: Session, row, *, guard, operation) -> None:
    guard(session, row, operation=operation)
