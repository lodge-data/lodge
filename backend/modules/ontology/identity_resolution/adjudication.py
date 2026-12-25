"""LLM adjudication of review-band resolution candidates (program doc 7D).

Scoring backends route ambiguous pairs to the review queue; the
adjudicator reads both entity records with their evidence and attaches a
categorical verdict (``merge`` / ``distinct`` / ``unsure``) plus a
rationale to the candidate's evidence payload. Verdicts NEVER mutate
candidate actions or merge anything — they exist to rank and explain the
review queue for operators, and to become training labels for the group
scorer. Auto-applying verdicts is a separate, policy-gated feature.

Prompt ``adj-v1`` is byte-stable for caching; bump the version on any
change so stored verdicts remain comparable.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm.attributes import flag_modified
from sqlmodel import Session, col, select

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_resolution_decisions import (
    RESOLUTION_DECISION_PROPOSED,
    EntityResolutionDecision,
)
from backend.models.knowledge.identity_resolution import EntityResolutionCandidate

ADJUDICATION_PROMPT_VERSION = "adj-v1"
ADJUDICATION_VERDICTS = ("merge", "distinct", "unsure")
ADJUDICATION_KEY = "adjudication"
DEFAULT_MAX_OUTPUT_TOKENS = 512

RESOLUTION_CANDIDATE_REVIEW = "review"


def adjudication_system_prompt() -> str:
    return (
        "You adjudicate whether two entity records refer to the same "
        "real-world entity.\n\n"
        "Rules:\n"
        "1. Judge from the evidence given; never invent facts.\n"
        "2. Different surface names do NOT imply different entities — "
        "titles, initials, nicknames, and role references are common. "
        "Conflicting hard facts (different identifiers, incompatible "
        "attributes) DO imply different entities.\n"
        "3. Verdict is categorical: 'merge' when the records clearly "
        "refer to one entity, 'distinct' when they clearly do not, "
        "'unsure' when the evidence is genuinely insufficient.\n"
        "4. Cite the decisive evidence in the rationale, briefly.\n\n"
        'Respond with a single JSON object: {"verdict": '
        '"merge|distinct|unsure", "rationale": "..."}. No prose outside '
        "the JSON."
    )


def render_candidate_for_adjudication(
    source: Entity,
    candidate: Entity,
    evidence: dict[str, Any],
) -> str:
    def _entity_block(label: str, entity: Entity) -> str:
        properties = {
            key: value
            for key, value in (entity.properties or {}).items()
            if not str(key).startswith("__")
        }
        return (
            f"{label}:\n"
            f"  name: {entity.canonical_name}\n"
            f"  type: {entity.entity_type}\n"
            f"  aliases: {sorted(entity.aliases or [])}\n"
            f"  properties: {json.dumps(properties, sort_keys=True, default=str)}\n"
            f"  context: {entity.context_summary or ''}"
        )

    scorer_evidence = json.dumps(
        {k: v for k, v in (evidence or {}).items() if k != ADJUDICATION_KEY},
        sort_keys=True,
        default=str,
    )
    return (
        _entity_block("Record A", source)
        + "\n\n"
        + _entity_block("Record B", candidate)
        + f"\n\nScorer evidence: {scorer_evidence}"
    )


def parse_adjudication_response(raw_text: str) -> dict[str, str]:
    text = raw_text.strip()
    if text.startswith("```"):
        first_newline = text.find("\n")
        text = text[first_newline + 1 :] if first_newline != -1 else text
        if text.rstrip().endswith("```"):
            text = text.rstrip()[:-3]
    payload = json.loads(text)
    if not isinstance(payload, dict):
        raise ValueError("adjudication response must be a JSON object")
    verdict = str(payload.get("verdict", "")).strip().lower()
    if verdict not in ADJUDICATION_VERDICTS:
        raise ValueError(f"unknown adjudication verdict {verdict!r}")
    return {"verdict": verdict, "rationale": str(payload.get("rationale", ""))[:2000]}


def adjudicate_review_candidates(
    session: Session,
    client: Any,
    *,
    model: str,
    provider: str,
    project_id: uuid.UUID,
    run_id: uuid.UUID | None = None,
    limit: int = 50,
    max_output_tokens: int = DEFAULT_MAX_OUTPUT_TOKENS,
    commit_every: int = 0,
    failure_stop: int = 12,
) -> dict[str, int]:
    """Attach verdicts to unadjudicated review candidates; returns stats.

    ``commit_every`` > 0 commits after every N processed candidates so a
    killed run keeps its verdicts (long CLI runs opt in; transactional
    callers leave it 0). ``failure_stop`` consecutive failures stop the
    run -- a systemic provider failure (quota wall, dead endpoint) should
    halt, not burn through the remaining queue.
    """

    stmt = (
        select(EntityResolutionCandidate)
        .where(col(EntityResolutionCandidate.project_id) == project_id)
        .where(col(EntityResolutionCandidate.action) == RESOLUTION_CANDIDATE_REVIEW)
        # A review candidate is linked to a still-"proposed" decision until
        # an operator decides it. A run always links review candidates to a
        # proposed decision, so filtering on decision_id IS NULL would match
        # nothing post-run; we target the pending-decision band instead.
        .join(
            EntityResolutionDecision,
            col(EntityResolutionCandidate.decision_id) == col(EntityResolutionDecision.id),
        )
        .where(col(EntityResolutionDecision.status) == RESOLUTION_DECISION_PROPOSED)
        .order_by(col(EntityResolutionCandidate.created_at).asc())
    )
    if run_id is not None:
        stmt = stmt.where(col(EntityResolutionCandidate.run_id) == run_id)
    stats = {"considered": 0, "adjudicated": 0, "skipped": 0, "failed": 0, "stopped_early": 0}
    consecutive_failures = 0
    for candidate_row in session.exec(stmt):
        if stats["adjudicated"] + stats["failed"] >= limit:
            break
        stats["considered"] += 1
        evidence = dict(candidate_row.evidence or {})
        if ADJUDICATION_KEY in evidence:
            stats["skipped"] += 1
            continue
        source = (
            session.get(Entity, candidate_row.source_entity_id)
            if candidate_row.source_entity_id
            else None
        )
        other = (
            session.get(Entity, candidate_row.candidate_entity_id)
            if candidate_row.candidate_entity_id
            else None
        )
        if source is None or other is None:
            stats["skipped"] += 1
            continue
        record: dict[str, str] = {
            "prompt_version": ADJUDICATION_PROMPT_VERSION,
            "provider": provider,
            "model": model,
            "adjudicated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        }
        try:
            response = client.chat.completions.create(
                model=model,
                messages=[
                    {"role": "system", "content": adjudication_system_prompt()},
                    {
                        "role": "user",
                        "content": render_candidate_for_adjudication(source, other, evidence),
                    },
                ],
                max_tokens=max_output_tokens,
            )
            verdict = parse_adjudication_response(response.choices[0].message.content or "")
            record.update(verdict)
            record["state"] = "complete"
            stats["adjudicated"] += 1
            consecutive_failures = 0
        except Exception as exc:  # categorical failure; caller decides retries
            consecutive_failures += 1
            record["state"] = "failed"
            record["error"] = f"{type(exc).__name__}: {exc}"[:500]
            stats["failed"] += 1
        evidence[ADJUDICATION_KEY] = record
        candidate_row.evidence = evidence
        flag_modified(candidate_row, "evidence")
        session.add(candidate_row)
        if commit_every and (stats["adjudicated"] + stats["failed"]) % commit_every == 0:
            session.commit()
        if consecutive_failures >= failure_stop:
            stats["stopped_early"] = 1
            break
    session.flush()
    return stats


__all__ = [
    "ADJUDICATION_KEY",
    "ADJUDICATION_PROMPT_VERSION",
    "ADJUDICATION_VERDICTS",
    "adjudicate_review_candidates",
    "adjudication_system_prompt",
    "parse_adjudication_response",
    "render_candidate_for_adjudication",
]
