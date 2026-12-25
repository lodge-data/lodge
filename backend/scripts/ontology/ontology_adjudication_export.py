"""Export LLM adjudication verdicts as labeled training pairs.

The adjudicator attaches a ``merge`` / ``distinct`` / ``unsure`` verdict to
each review-band candidate the resolver could not auto-decide (see
``adjudication.py``). Those verdicts are teacher labels for the group scorer,
so this renders them into the same labeled-pair shape the operator-decision
export produces -- the two JSONL files concatenate into one training set.

Only verdicts on candidates whose decision is still ``proposed`` are exported,
so an LLM label never double-counts a pair an operator later accepted or
rejected (that pair is the decision exporter's authoritative example).
``unsure`` and failed adjudications carry no usable label and are skipped.
Verdicts never merge anything; this export is read-only.

Example:
    python -m backend.scripts.ontology.ontology_adjudication_export \
        --project-id <uuid> --output adjudications.jsonl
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
    RESOLUTION_DECISION_PROPOSED,
    EntityResolutionDecision,
)
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_CANDIDATE_REVIEW,
    EntityResolutionCandidate,
)
from backend.modules.ontology.foundry.datasets import write_jsonl
from backend.modules.ontology.identity_resolution.adjudication import ADJUDICATION_KEY
from backend.scripts.ontology.ontology_cli_db import create_ontology_cli_engine

# Verdict values double as labels; "unsure" carries no usable training signal.
_TRAINABLE_VERDICTS = {"merge", "distinct"}


def adjudication_pair_rows(
    session: Session,
    *,
    project_id: uuid.UUID,
    batch_size: int = 1_000,
) -> Iterator[dict[str, Any]]:
    """Yield one labeled pair row per trainable adjudication verdict."""

    statement = (
        select(EntityResolutionCandidate, EntityResolutionDecision)
        .where(col(EntityResolutionCandidate.project_id) == project_id)
        .where(col(EntityResolutionCandidate.action) == RESOLUTION_CANDIDATE_REVIEW)
        # A review candidate links to a still-"proposed" decision until an
        # operator decides it; once decided, the operator label is authoritative
        # and the decision exporter owns that pair, so only proposed ones here.
        .join(
            EntityResolutionDecision,
            col(EntityResolutionCandidate.decision_id) == col(EntityResolutionDecision.id),
        )
        .where(col(EntityResolutionDecision.status) == RESOLUTION_DECISION_PROPOSED)
        .order_by(col(EntityResolutionCandidate.created_at).asc())
        .execution_options(yield_per=batch_size)
    )
    for candidate, decision in session.exec(statement):
        record = (candidate.evidence or {}).get(ADJUDICATION_KEY)
        if not isinstance(record, dict) or record.get("state") != "complete":
            continue
        verdict = str(record.get("verdict") or "")
        if verdict not in _TRAINABLE_VERDICTS:
            continue
        # Use the decision's point-in-time snapshots (what the resolver and the
        # adjudicator actually saw), not the live entities -- the verdict labels
        # that pair, and review-band decisions store the full snapshot. This also
        # avoids a per-row entity fetch and matches ``ontology_decision_export``.
        left = dict(decision.source_entity_snapshot or {})
        right = dict(decision.candidate_entity_snapshot or {})
        if not left or not right:
            continue
        scorer_evidence = {
            key: value
            for key, value in (candidate.evidence or {}).items()
            if key != ADJUDICATION_KEY
        }
        yield {
            "label": verdict,
            "entity_type": candidate.entity_type_name,
            "pair_key": candidate.pair_key,
            "left": left,
            "right": right,
            "evidence": {
                "source_kind": candidate.source_kind,
                "scorer": scorer_evidence,
            },
            "provenance": {
                "project_id": str(candidate.project_id),
                "candidate_id": str(candidate.id),
                "resolution_run_id": str(candidate.run_id),
                "label_source": "llm_adjudication",
                "provider": record.get("provider"),
                "model": record.get("model"),
                "prompt_version": record.get("prompt_version"),
                "adjudicated_at": record.get("adjudicated_at"),
                "rationale": record.get("rationale", ""),
            },
        }


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(sys.argv[1:] if argv is None else argv)
    engine = create_ontology_cli_engine()
    with Session(engine) as session:
        count, sha = write_jsonl(
            Path(args.output),
            adjudication_pair_rows(session, project_id=args.project_id),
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
