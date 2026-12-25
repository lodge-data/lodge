"""Parse an LLM response into a :class:`RefinementProposal`.

Reuses the tolerant JSON extraction the tabular LLM proposer already
ships (fenced blocks, first balanced object) so a provider that wraps its
JSON in prose still parses. On any failure the caller gets a short,
operator-actionable reason string instead of an exception.
"""

from __future__ import annotations

import logging
from typing import Optional

from backend.modules.ontology.llm_proposers.parsing import _parse_response_with_reason
from backend.modules.ontology.schema_refiner.proposal import (
    ProposalShapeError,
    RefinementProposal,
    proposal_from_mapping,
)

logger = logging.getLogger(__name__)


def parse_llm_proposal(raw: str) -> tuple[Optional[RefinementProposal], Optional[str]]:
    """Return ``(proposal, None)`` on success or ``(None, reason)`` on failure.

    ``reason`` mirrors the tabular proposer's style: short and fixable from
    the dashboard ("LLM returned non-JSON content.", "AI proposal malformed:
    entity_types[...]: disposition '...' must be one of ...").
    """
    parsed, reason = _parse_response_with_reason(raw)
    if parsed is None:
        return None, reason
    try:
        proposal = proposal_from_mapping(parsed)
    except ProposalShapeError as exc:
        logger.warning("Schema refiner proposal malformed: %s", exc)
        return None, f"AI proposal malformed: {exc}"
    return proposal, None


__all__ = ["parse_llm_proposal"]
