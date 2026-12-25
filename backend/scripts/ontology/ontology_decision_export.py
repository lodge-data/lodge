"""Export resolution decisions as labeled training pairs.

Every accepted or rejected entity-resolution decision is a labeled
example for the group scorer: two point-in-time entity snapshots (stored
on the decision row itself, so the pair reflects exactly what the
resolver saw), the evidence that drove the decision, and a categorical
label — ``merge`` for accepted, ``distinct`` for rejected. Operator
involvement and provenance ride along so training runs can weight or
filter by label source.

Example:
    python -m backend.scripts.ontology.ontology_decision_export \
        --project-id <uuid> --output decisions.jsonl
"""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from pathlib import Path
from typing import Any, Iterator

from sqlmodel import Session, col, select

from backend.models.knowledge.entity_resolution_decisions import (
    RESOLUTION_DECISION_ACCEPTED,
    RESOLUTION_DECISION_REJECTED,
    EntityResolutionDecision,
)
from backend.modules.ontology.foundry.datasets import write_jsonl
from backend.scripts.ontology.ontology_cli_db import create_ontology_cli_engine

_LABELS = {
    RESOLUTION_DECISION_ACCEPTED: "merge",
    RESOLUTION_DECISION_REJECTED: "distinct",
}


def decision_pair_rows(
    session: Session,
    *,
    project_id: uuid.UUID,
    batch_size: int = 1_000,
) -> Iterator[dict[str, Any]]:
    """Yield one labeled pair row per accepted/rejected decision."""

    statement = (
        select(EntityResolutionDecision)
        .where(col(EntityResolutionDecision.project_id) == project_id)
        .where(col(EntityResolutionDecision.status).in_(tuple(_LABELS)))
        .order_by(col(EntityResolutionDecision.created_at).asc())
        .execution_options(yield_per=batch_size)
    )
    for decision in session.exec(statement):
        yield {
            "label": _LABELS[decision.status],
            "entity_type": decision.entity_type_name,
            "pair_key": decision.pair_key,
            "left": dict(decision.source_entity_snapshot or {}),
            "right": dict(decision.candidate_entity_snapshot or {}),
            "evidence": {
                "source_kind": decision.source_kind,
                "label": decision.evidence_label,
                "value": decision.evidence_value,
            },
            "provenance": {
                "project_id": str(decision.project_id),
                "decision_id": str(decision.id),
                "resolution_run_id": (
                    str(decision.resolution_run_id)
                    if decision.resolution_run_id
                    else None
                ),
                "decided_by_operator": decision.decided_by is not None,
                "decided_at": (
                    decision.decided_at.isoformat() if decision.decided_at else None
                ),
                "decision_note": decision.decision_note or "",
            },
        }


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(sys.argv[1:] if argv is None else argv)
    engine = create_ontology_cli_engine()
    with Session(engine) as session:
        count, sha = write_jsonl(
            Path(args.output),
            decision_pair_rows(session, project_id=args.project_id),
        )
    print(json.dumps({"rows": count, "sha256": sha, "output": args.output}))
    return 0


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-id", type=uuid.UUID, required=True)
    parser.add_argument("--output", required=True)
    return parser.parse_args(argv)


if __name__ == "__main__":
    raise SystemExit(main())
