"""Claim segmentation and citation persistence for agent chat answers."""

from __future__ import annotations

import json
import re
import uuid
from typing import Any

from sqlmodel import Session

from backend.core.agent._citation_refs import parse_asset_refs
from backend.models.assets.edges import EMITTER_KIND_AGENT, EmitterEnvelope
from backend.modules.assets import AssetKind
from backend.modules.lineage.service import record_citations
from backend.modules.lineage.service.types import CITATION_EDGE_TYPES

MAX_CLAIMS = 24
MAX_SOURCES_PER_CLAIM = 6


def build_claim_citation_payload(
    text: str,
    source_refs: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Attach available Lodge source refs to each final-answer claim.

    The final-answer validator is deliberately strict: if there are
    substantive claims but no source refs, the caller must fail or repair
    before showing the answer as complete.
    """

    claims = _split_claims(text)
    if not claims:
        return []
    sources = source_refs[:MAX_SOURCES_PER_CLAIM]
    if not sources:
        raise ValueError("Final answer contains claims but no Lodge source_refs to cite.")
    return [
        {
            "claim_id": f"claim-{index + 1}",
            "text": claim_text,
            "range": {"start": start, "end": end},
            "sources": sources,
        }
        for index, (claim_text, start, end) in enumerate(claims[:MAX_CLAIMS])
    ]


def record_claim_citations(
    session: Session,
    *,
    conversation_id: uuid.UUID,
    message_id: uuid.UUID,
    text: str,
    payload: list[dict[str, Any]],
    user_id: uuid.UUID | None,
    model_id: str | None,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
) -> list[dict[str, Any]]:
    """Materialize claim citations as source -> conversation lineage edges."""

    recorded_payload: list[dict[str, Any]] = []
    for claim in payload:
        claim_id = str(claim.get("claim_id") or "")
        raw_range = claim.get("range")
        range_payload: dict[str, Any] = raw_range if isinstance(raw_range, dict) else {}
        start = range_payload.get("start")
        end = range_payload.get("end")
        if not claim_id or not isinstance(start, int) or not isinstance(end, int):
            continue
        source_refs = _as_citations(claim.get("sources"))
        sources = parse_asset_refs(source_refs, default_edge_type="cites")
        if not sources:
            continue
        edges = record_citations(
            session,
            target_kind=AssetKind.CONVERSATION,
            target_id=conversation_id,
            target_locator={
                "message_id": str(message_id),
                "claim_id": claim_id,
                "start_offset": start,
                "end_offset": end,
            },
            sources=sources,
            emitter=EmitterEnvelope(
                emitter_kind=EMITTER_KIND_AGENT,
                user_id=user_id,
                model_id=model_id,
                conversation_id=conversation_id,
            ),
            tenant_id=tenant_id,
            expected_project_id=project_id,
        )
        by_source = {
            _source_key(
                edge.upstream_kind,
                str(edge.upstream_id),
                edge.locator,
                edge.edge_type,
            ): edge
            for edge in edges
        }
        out_sources: list[dict[str, Any]] = []
        for source in source_refs:
            if not isinstance(source, dict):
                continue
            kind = source.get("kind")
            asset_id = source.get("id")
            if not isinstance(kind, str) or not isinstance(asset_id, str):
                continue
            edge_type = source.get("edge_type")
            edge = by_source.get(
                _source_key(
                    kind,
                    asset_id,
                    source.get("locator"),
                    edge_type if isinstance(edge_type, str) and edge_type else "cites",
                )
            )
            if edge is None:
                continue
            out_sources.append(
                {
                    "edge_id": str(edge.id),
                    "kind": kind,
                    "id": asset_id,
                    "locator": source.get("locator"),
                    "label": source.get("label"),
                    "edge_type": edge.edge_type,
                }
            )
        if out_sources:
            recorded_payload.append(
                {
                    "claim_id": claim_id,
                    "text": text[start:end],
                    "range": {"start": start, "end": end},
                    "sources": out_sources,
                }
            )
    return recorded_payload


def _as_citations(raw: Any) -> list[Any]:
    """The refs with a lineage label replaced by ``cites``.

    Tools label what they return with how it was made (``generated_from`` for a file
    or app the agent delivered). Citing that in an answer is a plain citation, and
    recording it must not fail a turn that is already written.
    """
    if not isinstance(raw, list):
        return []
    return [
        {**ref, "edge_type": "cites"}
        if isinstance(ref, dict)
        and ref.get("edge_type")
        and ref["edge_type"] not in CITATION_EDGE_TYPES
        else ref
        for ref in raw
    ]


def _source_key(
    kind: str,
    asset_id: str,
    locator: Any,
    edge_type: str,
) -> tuple[str, str, str, str]:
    try:
        locator_key = json.dumps(locator, separators=(",", ":"), sort_keys=True)
    except (TypeError, ValueError):
        locator_key = repr(locator)
    return kind, asset_id, locator_key, edge_type


_CLAIM_RE = re.compile(r"[^.!?\n]+(?:[.!?]|\n|$)")


def _split_claims(text: str) -> list[tuple[str, int, int]]:
    out: list[tuple[str, int, int]] = []
    for match in _CLAIM_RE.finditer(text):
        raw = match.group(0)
        stripped = raw.strip()
        if not _is_substantive_claim(stripped):
            continue
        leading = len(raw) - len(raw.lstrip())
        trailing = len(raw.rstrip())
        start = match.start() + leading
        end = match.start() + trailing
        out.append((stripped, start, end))
        if len(out) >= MAX_CLAIMS:
            break
    return out


def _is_substantive_claim(text: str) -> bool:
    cleaned = text.strip(" -*`#>")
    if len(cleaned) < 24:
        return False
    lower = cleaned.lower()
    if lower.startswith(("done:", "sure", "okay", "ok,")):
        return False
    if lower.startswith(("i ", "i'll ", "i will ", "let me ")):
        return False
    return any(ch.isalpha() for ch in cleaned)
