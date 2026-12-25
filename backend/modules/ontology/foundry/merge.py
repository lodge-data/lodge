"""Document-level merge of per-chunk extractions (program doc 7E).

Even with a carried entity roster, two chunks can independently mint a
record for the same entity. Merging is therefore a miniature
entity-resolution problem scoped to one document: fold records whose
normalized name or alias sets overlap, union their aliases / mentions /
salient context, re-point every relation onto the surviving record_ids,
and drop relations whose endpoints vanished. The result is one
``DocumentExtraction`` indistinguishable in shape from a single-call
extraction.
"""

from __future__ import annotations

from typing import Literal

from backend.modules.ontology.foundry.records import (
    DocumentExtraction,
    EntityRecord,
    RecordRelation,
)
from backend.modules.ontology.foundry.records_schema import roster_record_id


def normalize_entity_name(value: str) -> str:
    return " ".join(value.lower().replace(".", " ").replace(",", " ").split())


def _name_set(record: EntityRecord) -> set[str]:
    names = {normalize_entity_name(record.canonical_name)}
    names.update(normalize_entity_name(alias) for alias in record.aliases)
    names.update(normalize_entity_name(claim.name) for claim in record.same_as)
    names.discard("")
    return names


def merge_chunk_extractions(
    document_id: str,
    chunk_extractions: list[DocumentExtraction],
    *,
    extractor: dict[str, str],
) -> DocumentExtraction:
    """Consolidate per-chunk extractions into one document extraction."""

    canonical_records: list[EntityRecord] = []
    name_to_index: dict[str, int] = {}  # normalized name -> canonical idx
    # (chunk_index, relation, local->canonical map) deferred until all
    # records across all chunks are folded.
    pending_relations: list[tuple[RecordRelation, dict[str, str]]] = []
    roster_ids: dict[str, str] = {}  # roster-facing id -> canonical record_id
    states: list[str] = []
    notes: list[str] = []
    unparsed_records: list[dict] = []
    unparsed_relations: list[dict] = []
    teacher_traces: list[dict] = []

    for chunk_index, extraction in enumerate(chunk_extractions):
        states.append(extraction.extraction_state)
        if extraction.notes:
            notes.append(f"chunk {chunk_index}: {extraction.notes}")
        # Parked (unparseable) items are pipeline data: carry them through the
        # merge so persistence can record them, never silently drop them here.
        unparsed_records.extend(extraction.unparsed_records)
        unparsed_relations.extend(extraction.unparsed_relations)
        teacher_traces.extend(extraction.teacher_traces)
        local_to_canonical: dict[str, str] = {}
        for record in extraction.records:
            names = _name_set(record)
            match_idx = next(
                (name_to_index[name] for name in names if name in name_to_index),
                None,
            )
            if match_idx is None:
                canonical_id = f"r{len(canonical_records) + 1}"
                canonical_records.append(record.model_copy(update={"record_id": canonical_id}))
                match_idx = len(canonical_records) - 1
            else:
                _absorb_into(canonical_records[match_idx], record)
            for name in _name_set(canonical_records[match_idx]):
                name_to_index.setdefault(name, match_idx)
            # A later chunk cites a roster entity by the id the roster showed
            # it, not by a local rN, so that id has to map home too.
            roster_ids.setdefault(
                roster_record_id(canonical_records[match_idx].canonical_name),
                canonical_records[match_idx].record_id,
            )
            local_to_canonical[record.record_id] = canonical_records[match_idx].record_id
        for relation in extraction.relations:
            pending_relations.append((relation, local_to_canonical))

    valid_ids = {record.record_id for record in canonical_records}
    seen_relations: set[tuple[str, str, str, str]] = set()
    relations: list[RecordRelation] = []
    for relation, mapping in pending_relations:
        subject = _resolve_endpoint(relation.subject_record_id, mapping, roster_ids)
        obj = _resolve_endpoint(relation.object_record_id, mapping, roster_ids)
        if subject not in valid_ids or obj not in valid_ids:
            unparsed_relations.append(
                {
                    "item": relation.model_dump(),
                    "reason": "merge: endpoints did not map to canonical records",
                }
            )
            continue
        key = (subject, relation.predicate, obj, relation.polarity)
        if key in seen_relations:
            continue
        seen_relations.add(key)
        relations.append(
            relation.model_copy(update={"subject_record_id": subject, "object_record_id": obj})
        )

    state: Literal["complete", "partial", "failed"]
    if any(s == "failed" for s in states):
        state = "failed"
    elif any(s != "complete" for s in states):
        state = "partial"
    else:
        state = "complete"
    return DocumentExtraction(
        document_id=document_id,
        extraction_state=state,
        records=canonical_records,
        relations=relations,
        notes="; ".join(notes)[:500],
        extractor=extractor,
        unparsed_records=unparsed_records,
        unparsed_relations=unparsed_relations,
        teacher_traces=teacher_traces,
    )


def _resolve_endpoint(
    record_id: str,
    mapping: dict[str, str],
    roster_ids: dict[str, str],
) -> str | None:
    """Map a relation endpoint onto a canonical record.

    A chunk cites its own records by local id and roster entities by the id
    the roster showed it. Both are real references; only the first used to
    resolve, which silently dropped every cross-chunk relation.
    """

    local = mapping.get(record_id)
    if local is not None:
        return local
    return roster_ids.get(record_id)


def _absorb_into(canonical: EntityRecord, other: EntityRecord) -> None:
    """Union ``other`` into ``canonical`` in place.

    Same-as claims are unioned by name, keeping the first basis seen: two
    chunks asserting the same identity is one claim, not two, and the reason
    does not improve by being restated.
    """

    existing_aliases = {normalize_entity_name(a) for a in canonical.aliases}
    canonical_norm = normalize_entity_name(canonical.canonical_name)
    for alias in [other.canonical_name, *other.aliases]:
        norm = normalize_entity_name(alias)
        if norm and norm != canonical_norm and norm not in existing_aliases:
            existing_aliases.add(norm)
            canonical.aliases.append(alias)
    existing_claims = {normalize_entity_name(c.name) for c in canonical.same_as}
    for claim in other.same_as:
        norm = normalize_entity_name(claim.name)
        if norm and norm != canonical_norm and norm not in existing_claims:
            existing_claims.add(norm)
            canonical.same_as.append(claim)
    seen_roles = set(canonical.roles)
    for role in other.roles:
        if role not in seen_roles:
            seen_roles.add(role)
            canonical.roles.append(role)
    for key, value in (other.attributes or {}).items():
        canonical.attributes.setdefault(key, value)
    canonical.mentions.extend(other.mentions)
    seen_context = set(canonical.salient_context)
    for cue in other.salient_context:
        if cue not in seen_context:
            seen_context.add(cue)
            canonical.salient_context.append(cue)


__all__ = ["merge_chunk_extractions", "normalize_entity_name"]
