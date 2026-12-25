"""Contrastive coreference pairs from entity-record extractions.

Within one document, two mentions of the same record corefer — that is a
free positive pair for the blocking encoder, and it is exactly the signal
that teaches "Dr. M" and "Mark Millbrook, M.D." to land near each other.
Mentions of *different* records in the same document are hard negatives:
same domain, same context distribution, different entity.

Pair generation is deterministic (no randomness) so dataset snapshots are
reproducible from the same extractions.
"""

from __future__ import annotations

from itertools import combinations
from typing import Any, Iterable, Iterator

from backend.modules.ontology.foundry.records import DocumentExtraction, EntityRecord

DEFAULT_MAX_POSITIVES_PER_RECORD = 6
DEFAULT_MAX_NEGATIVES_PER_RECORD = 6


def coref_pairs_for_extraction(
    extraction: DocumentExtraction,
    *,
    max_positives_per_record: int = DEFAULT_MAX_POSITIVES_PER_RECORD,
    max_negatives_per_record: int = DEFAULT_MAX_NEGATIVES_PER_RECORD,
) -> Iterator[dict[str, Any]]:
    """Yield contrastive pair rows for one document extraction."""

    records = [record for record in extraction.records if record.mentions]
    for record in records:
        yield from _positive_pairs(extraction, record, limit=max_positives_per_record)
        yield from _hard_negative_pairs(extraction, record, records, limit=max_negatives_per_record)


def coref_pairs_for_extractions(
    extractions: Iterable[DocumentExtraction],
    **kwargs: int,
) -> Iterator[dict[str, Any]]:
    for extraction in extractions:
        yield from coref_pairs_for_extraction(extraction, **kwargs)


def _positive_pairs(
    extraction: DocumentExtraction,
    record: EntityRecord,
    *,
    limit: int,
) -> Iterator[dict[str, Any]]:
    # A positive pair asserts two surfaces denote one entity, and that becomes
    # a training label. An unsupported consolidation therefore does not just
    # corrupt one document -- it teaches the blocking encoder that Casimiro
    # GONZALEZ and Gabino GONZALEZ are the same man, everywhere, forever. Only
    # mine records whose identity the reader actually stated a basis for.
    if _consolidation_is_unsupported(record):
        return
    pairs = combinations(record.mentions, 2)
    emitted = 0
    for anchor, other in pairs:
        if emitted >= limit:
            return
        # Pairs whose surfaces differ teach the hard lesson; identical
        # surfaces still anchor context similarity but rank last, so skip
        # them once any differing-surface pair exists for this record.
        if anchor.surface == other.surface and _has_differing_surfaces(record):
            continue
        emitted += 1
        yield _pair_row(
            extraction,
            kind="positive",
            anchor_record=record,
            anchor=anchor,
            other_record=record,
            other=other,
        )


def _consolidation_is_unsupported(record: EntityRecord) -> bool:
    """Does this record fold distinct surfaces together with nothing to show?

    A record whose mentions all share one surface asserts no identity beyond
    "this string appeared twice", which is safe to mine. One that spans
    differing surfaces is asserting coreference, and is only trustworthy as a
    label when the reader said why -- a same-as claim carrying a basis.
    """

    if not _has_differing_surfaces(record):
        return False
    return not any((claim.basis or "").strip() for claim in record.same_as)


def _hard_negative_pairs(
    extraction: DocumentExtraction,
    record: EntityRecord,
    records: list[EntityRecord],
    *,
    limit: int,
) -> Iterator[dict[str, Any]]:
    anchor = record.mentions[0]
    emitted = 0
    for other_record in records:
        if other_record.record_id == record.record_id:
            continue
        for other in other_record.mentions:
            if emitted >= limit:
                return
            emitted += 1
            yield _pair_row(
                extraction,
                kind="hard_negative",
                anchor_record=record,
                anchor=anchor,
                other_record=other_record,
                other=other,
            )
            break  # one mention per opposing record keeps negatives diverse


def _has_differing_surfaces(record: EntityRecord) -> bool:
    surfaces = {mention.surface for mention in record.mentions}
    return len(surfaces) > 1


def _pair_row(
    extraction: DocumentExtraction,
    *,
    kind: str,
    anchor_record: EntityRecord,
    anchor: Any,
    other_record: EntityRecord,
    other: Any,
) -> dict[str, Any]:
    return {
        "pair_kind": kind,
        "document_id": extraction.document_id,
        "anchor": {
            "record_id": anchor_record.record_id,
            "entity_type": anchor_record.entity_type,
            "surface": anchor.surface,
            "context": anchor.context,
        },
        "other": {
            "record_id": other_record.record_id,
            "entity_type": other_record.entity_type,
            "surface": other.surface,
            "context": other.context,
        },
        "surfaces_differ": anchor.surface != other.surface,
        "extractor": dict(extraction.extractor),
    }


__all__ = [
    "DEFAULT_MAX_NEGATIVES_PER_RECORD",
    "DEFAULT_MAX_POSITIVES_PER_RECORD",
    "coref_pairs_for_extraction",
    "coref_pairs_for_extractions",
]
