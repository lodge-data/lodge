"""Tolerant parsing of extraction-model responses into ``DocumentExtraction``."""

from __future__ import annotations

import json
from typing import Any

from pydantic import ValidationError

from backend.modules.ontology.foundry.records_schema import (
    DocumentExtraction,
    EntityRecord,
    ExtractionState,
    RecordRelation,
)


class ExtractionOutputTruncatedError(ValueError):
    """Raised when a model response ends before its JSON object is complete."""


def _strip_response_fence(text: str) -> str:
    text = text.strip()
    if not text.startswith("```"):
        return text
    first_newline = text.find("\n")
    text = text[first_newline + 1 :] if first_newline != -1 else text
    if text.rstrip().endswith("```"):
        text = text.rstrip()[:-3]
    return text.strip()


def _first_balanced_json_object(text: str) -> str | None:
    """Return the first complete JSON object embedded in ``text``.

    Small reasoning models sometimes emit a short hidden-thinking tag before
    the JSON despite the prompt. Accept a complete object if it is present, but
    do not accept trailing malformed JSON as complete.
    """

    start = text.find("{")
    if start == -1:
        return None
    depth = 0
    in_string = False
    escaped = False
    for index, char in enumerate(text[start:], start=start):
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return text[start : index + 1]
    return None


def parse_extraction_response(
    raw_text: str,
    *,
    document_id: str,
    extractor: dict[str, str],
    roster_record_ids: frozenset[str] = frozenset(),
) -> DocumentExtraction:
    """Validate a model response into a DocumentExtraction.

    ``roster_record_ids`` are the ids of entities carried in from earlier
    chunks (see ``roster_record_id``). A relation may cite one as an endpoint;
    it is not parked here because the chunk merge resolves it onto the
    canonical record.

    Tolerates markdown code fences, leading reasoning tags, and known provider
    key drift. A response cut off before its JSON object closes fails loudly;
    accepting a prefix would violate the extraction completeness contract.
    Validation remains per-item for complete JSON payloads.
    """

    text = _strip_response_fence(raw_text)
    json_text = _first_balanced_json_object(text) or text
    try:
        payload = json.loads(json_text)
    except json.JSONDecodeError as exc:
        if "{" in text and _first_balanced_json_object(text) is None:
            raise ExtractionOutputTruncatedError(
                "extraction response ended before the JSON object closed"
            ) from exc
        raise ValueError(f"extraction response is not valid JSON: {exc}") from exc
    if not isinstance(payload, dict):
        raise ValueError("extraction response must be a JSON object")

    def _failure_entry(item: Any, exc: ValidationError) -> dict[str, Any]:
        errors = exc.errors()
        if errors:
            first = errors[0]
            loc = ".".join(str(part) for part in first.get("loc", ()))
            reason = f"{loc}: {first.get('type', 'invalid')}"
        else:
            reason = "invalid"
        return {"item": item if isinstance(item, dict) else {"value": item}, "reason": reason}

    records: list[EntityRecord] = []
    unparsed_records: list[dict[str, Any]] = []
    record_arrays = [
        value
        for key in ("records", "entities", "additional_entities")
        if isinstance((value := payload.get(key)), list)
    ]
    if not record_arrays:
        raise ValueError(
            "extraction response omitted the required `records` array "
            "(accepted compatibility alias: `entities`)"
        )
    raw_records = [item for values in record_arrays for item in values]
    for item in raw_records if isinstance(raw_records, list) else []:
        try:
            records.append(EntityRecord.model_validate(item))
        except ValidationError as exc:
            unparsed_records.append(_failure_entry(item, exc))
    dropped_records = len(unparsed_records)

    relations: list[RecordRelation] = []
    unparsed_relations: list[dict[str, Any]] = []
    relation_arrays = [
        value
        for key in ("relations", "relationships")
        if isinstance((value := payload.get(key)), list)
    ]
    if not relation_arrays:
        # Historical Codex output placed relations inside each entity record.
        # EntityRecord validates those arrays and DocumentExtraction lifts them
        # after construction, so an absent top-level array is recoverable only
        # when that observed shape is actually present.
        has_nested_relations = any(
            isinstance(item, dict) and isinstance(item.get("relations"), list)
            for item in raw_records
        )
        if not has_nested_relations:
            raise ValueError(
                "extraction response omitted the required `relations` array "
                "(accepted compatibility aliases: `relationships` or nested "
                "record `relations`)"
            )
        relation_arrays = [[]]
    raw_relations = [item for values in relation_arrays for item in values]
    for item in raw_relations if isinstance(raw_relations, list) else []:
        try:
            relations.append(RecordRelation.model_validate(item))
        except ValidationError as exc:
            unparsed_relations.append(_failure_entry(item, exc))
    dropped_relations = len(unparsed_relations)

    state_raw = payload.get("extraction_state")
    state: ExtractionState = (
        state_raw if state_raw in ("complete", "partial", "failed") else "complete"
    )
    if dropped_records or dropped_relations:
        # Some paid output was lost: never report the document as fully clean.
        if state == "complete":
            state = "partial"

    notes_raw = payload.get("notes") or payload.get("extraction_note") or payload.get("note") or ""
    salvage_parts = []
    if dropped_records:
        salvage_parts.append(f"dropped {dropped_records} malformed record(s)")
    if dropped_relations:
        salvage_parts.append(f"dropped {dropped_relations} malformed relation(s)")
    notes = "; ".join(part for part in (str(notes_raw), *salvage_parts) if part)

    extraction = DocumentExtraction(
        document_id=document_id,
        extraction_state=state,
        records=records,
        relations=relations,
        notes=notes,
        extractor=extractor,
        unparsed_records=unparsed_records,
        unparsed_relations=unparsed_relations,
    )
    if not extraction.relation_endpoint_ids_valid(roster_record_ids):
        # Park relations whose endpoints don't resolve rather than failing the
        # document: the records themselves are intact and usable, and the
        # parked payloads stay re-processable.
        record_ids = {record.record_id for record in extraction.records} | roster_record_ids
        kept = []
        parked = list(extraction.unparsed_relations)
        for relation in extraction.relations:
            if relation.subject_record_id in record_ids and relation.object_record_id in record_ids:
                kept.append(relation)
            else:
                parked.append(
                    {
                        "item": relation.model_dump(),
                        "reason": "endpoints: unknown record ids",
                    }
                )
        dropped_endpoints = len(extraction.relations) - len(kept)
        extraction = extraction.model_copy(
            update={
                "relations": kept,
                "unparsed_relations": parked,
                "notes": "; ".join(
                    part
                    for part in (
                        extraction.notes,
                        f"dropped {dropped_endpoints} relation(s) with unknown record ids",
                    )
                    if part
                ),
            }
        )
    return extraction


__all__ = ["parse_extraction_response"]
