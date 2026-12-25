"""Exploration records: persist each agent search; roll up per run.

The provenance tiers nest: cited ⊂ consulted ⊂ explored frontier. The
artifact lineage edges record the first two
(backend/core/agent/agent_project_assets.py); this module records the
third and computes the per-run coverage summary —
``frontier N · read M · cited K`` — that makes "did the agent skip the
useful information?" answerable.
"""

from __future__ import annotations

import uuid
from typing import Any, Mapping, Sequence

from sqlmodel import Session, col, select

from backend.core.agent._source_refs import ref_key
from backend.models.agent_search_exploration import AgentSearchExploration
from backend.modules.search.agent_search.engine import GraphAssetSearchOutcome


def record_exploration(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    conversation_id: uuid.UUID | None,
    user_id: uuid.UUID,
    query: str,
    tool_name: str,
    options: Mapping[str, Any],
    outcome: GraphAssetSearchOutcome,
) -> AgentSearchExploration:
    """Persist one search's frontier. Caller commits."""
    record = AgentSearchExploration(
        tenant_id=tenant_id,
        project_id=project_id,
        conversation_id=conversation_id,
        user_id=user_id,
        query=query[:512],
        tool_name=tool_name,
        options=dict(options),
        frontier_size=len(outcome.frontier),
        source_counts=dict(outcome.source_counts),
        frontier=[
            {
                "kind": hit.kind,
                "id": str(hit.asset_id),
                "name": hit.name,
                "score": round(hit.score, 4),
                "signals": list(hit.signals),
                "introduced_by": hit.introduced_by,
                "locator": dict(hit.locator) if hit.locator is not None else None,
            }
            for hit in outcome.frontier[:50]
        ],
    )
    session.add(record)
    session.flush()
    return record


def cited_sources_from_claims(
    claim_citations: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Flatten claim-citation source refs for the coverage rollup; both
    agent hosts (chat stream, pipeline runtime) feed cited_refs this way."""
    sources: list[dict[str, Any]] = []
    for claim in claim_citations:
        claim_sources = claim.get("sources")
        if isinstance(claim_sources, list):
            sources.extend(s for s in claim_sources if isinstance(s, dict))
    return sources


def summarize_run_exploration(
    session: Session,
    *,
    conversation_id: uuid.UUID,
    consulted_refs: Sequence[Mapping[str, Any]] = (),
    cited_refs: Sequence[Mapping[str, Any]] = (),
) -> dict[str, Any] | None:
    """Coverage rollup for one conversation/run, or None when no searches.

    ``frontier`` is the union of every search's frontier (by asset);
    ``read`` is the frontier ∩ the loop's consulted-source ledger;
    ``cited`` is the frontier ∩ final claim-citation sources. Locators are
    ignored for the intersection — coverage is an asset-level question.
    """
    records = list(
        session.exec(
            select(AgentSearchExploration)
            .where(col(AgentSearchExploration.conversation_id) == conversation_id)
            .order_by(col(AgentSearchExploration.created_at).asc())
        ).all()
    )
    if not records:
        return None

    frontier_assets: dict[tuple[str, str], float] = {}
    for record in records:
        for item in record.frontier:
            key = (str(item.get("kind")), str(item.get("id")))
            score = float(item.get("score") or 0.0)
            frontier_assets[key] = max(frontier_assets.get(key, 0.0), score)

    def _asset_keys(refs: Sequence[Mapping[str, Any]]) -> set[tuple[str, str]]:
        return {ref_key(dict(ref))[:2] for ref in refs}

    consulted = _asset_keys(consulted_refs)
    cited = _asset_keys(cited_refs)
    read_keys = set(frontier_assets) & consulted
    cited_keys = set(frontier_assets) & cited
    skipped = {
        key: score
        for key, score in frontier_assets.items()
        if key not in read_keys
    }
    top_skipped = max(skipped.values(), default=None)

    return {
        "searches": len(records),
        "frontier": len(frontier_assets),
        "read": len(read_keys),
        "cited": len(cited_keys),
        "top_skipped_score": round(top_skipped, 4) if top_skipped is not None else None,
    }
