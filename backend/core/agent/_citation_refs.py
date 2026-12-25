"""Shared parser for the ``asset_refs`` parameter on agent write tools
(lineage redesign).

Fact-producing tools that take
free-form input (a markdown cell body, a paragraph of analysis text)
need a way for the agent to declare which source assets backed the
fact it just wrote. A uniform ``asset_refs`` parameter shape means each
tool exposes the same contract instead of
inventing per-tool source-discovery shapes.

This module owns the parsing. Each tool's ``schema()`` advertises
``asset_refs`` in the same JSON shape, and the action handler calls
:func:`parse_asset_refs` to turn the agent's input into the
``list[CitationSource]`` ``record_citations`` consumes. Invalid
entries are skipped with a structured log line rather than raising,
because citation emission is observability — a malformed ref must
not block the underlying write.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from backend.modules.asset_locators import LocatorValidationError, validate_asset_locator
from backend.modules.assets import AssetKind
from backend.modules.lineage.service import CitationSource

logger = logging.getLogger(__name__)


# Cap on the number of source refs the agent can attach to a single
# write. Real fact citations are 1-5 sources; anything above ~32 is
# either an agent loop / prompt-injection symptom or a mistake. The
# schema advertises it (advisory — most LLM clients ignore JSON-schema
# bounds) and ``parse_asset_refs`` enforces it (the gate).
MAX_ASSET_REFS = 32


# JSON schema fragment to drop into a tool's ``schema()`` properties
# block. Kept here so all citation-aware tools advertise the same
# shape — drift between tools would mean the agent has to
# remember per-tool variants, which the prompt budget can't afford.
ASSET_REFS_SCHEMA: dict[str, Any] = {
    "type": "array",
    "maxItems": MAX_ASSET_REFS,
    "description": (
        "Optional. When this write is an attested fact sourced from "
        "specific upstream assets, list them here so a citation edge "
        "lands in the lineage graph and the source attribution "
        "surfaces in the UI. Each ref is "
        "{kind, id, edge_type?, locator?}: ``kind`` is an AssetKind "
        "string ('document', 'datatable', 'entity', ...); ``id`` is "
        "the source asset's UUID; ``edge_type`` is the citation verb "
        "('cites' (default), 'quotes_from', 'evidence_for', "
        "'summarizes', 'contradicts', 'inspired_by'); ``locator`` is "
        "an optional sub-asset position dict whose shape depends on "
        "kind ({'row_ids': [...]} for datatables, "
        "{'paragraph_id': N} for documents, etc.). Omit when the "
        f"write is scaffolding rather than attestation. At most "
        f"{MAX_ASSET_REFS} refs per call; extras are dropped."
    ),
    "items": {
        "type": "object",
        "properties": {
            "kind": {"type": "string"},
            "id": {"type": "string"},
            "edge_type": {"type": "string"},
            "locator": {"type": "object"},
        },
        "required": ["kind", "id"],
    },
}


def parse_asset_refs(
    raw: Any,
    *,
    default_edge_type: str = "cites",
) -> list[CitationSource]:
    """Convert the agent's ``asset_refs`` payload into
    :class:`CitationSource` rows.

    Skips entries with unknown kinds, malformed UUIDs, or missing
    required fields — and logs each skip with a structured field —
    rather than raising. The caller's commit must not roll back
    because the agent passed a typo; citation emission is
    observability, not a correctness gate.

    ``default_edge_type`` is what ``CitationSource.edge_type``
    defaults to when the agent omits it. Each tool picks the default
    that matches its dominant use case (``cites`` is the generic
    catch-all; ``quotes_from`` fits document workspaces). The agent can always
    override per-ref by setting ``edge_type`` explicitly.
    """
    if raw is None:
        return []
    if not isinstance(raw, list):
        logger.warning("asset_refs is not a list: type=%s", type(raw).__name__)
        return []
    if len(raw) > MAX_ASSET_REFS:
        logger.warning(
            "asset_refs has %d entries (cap %d); truncating",
            len(raw),
            MAX_ASSET_REFS,
        )
        raw = raw[:MAX_ASSET_REFS]
    out: list[CitationSource] = []
    for index, ref in enumerate(raw):
        if not isinstance(ref, dict):
            logger.warning("asset_refs[%d] is not a dict; skipping", index)
            continue
        kind_raw = ref.get("kind")
        id_raw = ref.get("id")
        if not isinstance(kind_raw, str) or not isinstance(id_raw, str):
            logger.warning(
                "asset_refs[%d] missing kind/id strings; skipping",
                index,
            )
            continue
        try:
            kind = AssetKind(kind_raw)
        except ValueError:
            logger.warning(
                "asset_refs[%d] unknown kind %r; skipping",
                index,
                kind_raw,
            )
            continue
        try:
            asset_id = uuid.UUID(id_raw)
        except (TypeError, ValueError):
            logger.warning(
                "asset_refs[%d] malformed id %r; skipping",
                index,
                id_raw,
            )
            continue
        edge_type_raw = ref.get("edge_type")
        edge_type = (
            edge_type_raw if isinstance(edge_type_raw, str) and edge_type_raw else default_edge_type
        )
        locator_raw = ref.get("locator")
        if locator_raw is not None and not isinstance(locator_raw, dict):
            logger.warning(
                "asset_refs[%d] locator is not a dict; dropping locator",
                index,
            )
            locator = None
        else:
            try:
                locator = validate_asset_locator(
                    kind,
                    locator_raw,
                    role=f"asset_refs[{index}].locator",
                )
            except LocatorValidationError as exc:
                logger.warning(
                    "asset_refs[%d] malformed locator: %s; dropping locator",
                    index,
                    exc,
                )
                locator = None
        out.append(
            CitationSource(
                kind=kind,
                id=asset_id,
                edge_type=edge_type,
                locator=locator,
            )
        )
    return out
