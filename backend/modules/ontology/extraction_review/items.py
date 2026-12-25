"""Reviewable items of a held extraction: stable keys, readable shape, filtering.

A held ``DocumentExtraction`` is immutable, so an item's position is a stable
key: ``e<index>`` for the record at ``records[index]`` and ``r<index>`` for the
relation at ``relations[index]``.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from backend.core.ontology.extraction.single_pass_citations import (
    EvidenceLocator,
    entity_evidence_windows,
)
from backend.modules.ontology.foundry.records import DocumentExtraction, EntityRecord

ENTITY_KEY_PREFIX = "e"
RELATION_KEY_PREFIX = "r"


class UnknownReviewItemError(ValueError):
    """Raised when a decision names an item the extraction does not have."""


def entity_key(index: int) -> str:
    return f"{ENTITY_KEY_PREFIX}{index}"


def relation_key(index: int) -> str:
    return f"{RELATION_KEY_PREFIX}{index}"


def item_keys(extraction: DocumentExtraction) -> set[str]:
    return {entity_key(index) for index in range(len(extraction.records))} | {
        relation_key(index) for index in range(len(extraction.relations))
    }


def validate_item_keys(extraction: DocumentExtraction, keys: Iterable[str]) -> list[str]:
    """The distinct keys in request order; any unknown key is an error."""

    known = item_keys(extraction)
    ordered: list[str] = []
    for key in keys:
        if key not in known:
            raise UnknownReviewItemError(f"unknown review item: {key}")
        if key not in ordered:
            ordered.append(key)
    return ordered


def filter_extraction(extraction: DocumentExtraction, excluded: set[str]) -> DocumentExtraction:
    """The extraction without excluded records and relations.

    A relation is also dropped when either endpoint record is excluded: a
    relation whose subject or object the reviewer rejected must not land
    against an entity that was never written."""

    excluded_record_ids = {
        record.record_id
        for index, record in enumerate(extraction.records)
        if entity_key(index) in excluded
    }
    records = [
        record
        for index, record in enumerate(extraction.records)
        if entity_key(index) not in excluded
    ]
    relations = [
        relation
        for index, relation in enumerate(extraction.relations)
        if relation_key(index) not in excluded
        and relation.subject_record_id not in excluded_record_ids
        and relation.object_record_id not in excluded_record_ids
    ]
    return extraction.model_copy(update={"records": records, "relations": relations})


def _quote(locator: EvidenceLocator | None, window: str) -> dict[str, Any]:
    located = locator.locate(window) if locator is not None else None
    page = located.get("page_number") if located is not None else None
    return {"quote": window, "page_number": page, "located": located is not None}


def _entity_evidence(locator: EvidenceLocator | None, record: EntityRecord) -> list[dict[str, Any]]:
    contexts: list[str] = []
    for mention in record.mentions:
        if mention.context.strip() and mention.context not in contexts:
            contexts.append(mention.context)
    if not contexts:
        contexts = entity_evidence_windows(record)[:1]
    return [_quote(locator, context) for context in contexts]


def _pairs(values: dict[str, str]) -> list[dict[str, str]]:
    return [{"name": name, "value": value} for name, value in values.items()]


def review_items(extraction: DocumentExtraction, locator: EvidenceLocator | None) -> dict[str, Any]:
    """Entities grouped by type and relations as subject, predicate, object,
    each with its key and cited evidence (quote and page)."""

    groups: dict[str, list[dict[str, Any]]] = {}
    endpoint_by_record_id: dict[str, dict[str, str | None]] = {}
    for index, record in enumerate(extraction.records):
        key = entity_key(index)
        endpoint_by_record_id.setdefault(
            record.record_id, {"key": key, "name": record.canonical_name}
        )
        groups.setdefault(record.entity_type, []).append(
            {
                "key": key,
                "record_id": record.record_id,
                "name": record.canonical_name,
                "entity_type": record.entity_type,
                "aliases": list(record.aliases),
                "roles": list(record.roles),
                "properties": _pairs(record.attributes),
                "evidence": _entity_evidence(locator, record),
            }
        )
    relations = []
    for index, relation in enumerate(extraction.relations):
        evidence = (
            [_quote(locator, relation.evidence_context)]
            if relation.evidence_context.strip()
            else []
        )
        relations.append(
            {
                "key": relation_key(index),
                "subject": endpoint_by_record_id.get(relation.subject_record_id)
                or {"key": None, "name": relation.subject_record_id},
                "predicate": relation.predicate,
                "object": endpoint_by_record_id.get(relation.object_record_id)
                or {"key": None, "name": relation.object_record_id},
                "polarity": relation.polarity,
                "qualifiers": _pairs(relation.qualifiers),
                "evidence": evidence,
            }
        )
    return {
        "entity_groups": [
            {"entity_type": entity_type, "items": items} for entity_type, items in groups.items()
        ],
        "relations": relations,
        "unparsed_count": len(extraction.unparsed_records) + len(extraction.unparsed_relations),
    }


__all__ = [
    "UnknownReviewItemError",
    "entity_key",
    "filter_extraction",
    "item_keys",
    "relation_key",
    "review_items",
    "validate_item_keys",
]
