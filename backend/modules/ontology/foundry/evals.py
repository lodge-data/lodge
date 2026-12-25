"""Quality evaluation for foundry snapshots.

Two layers:

1. **Snapshot statistics** — descriptive health of an extraction run
   (failure rate, records per document, alias richness, pair mix). No
   gold data needed; computed for every snapshot so drift between
   extraction generations is visible immediately.
2. **Gold evaluation** — extraction quality against hand- or
   teacher-adjudicated gold documents: entity recall, alias recall,
   consolidation splits (the "Dr. M" failure mode: one real entity
   emitted as several records), and relation recall (loose endpoints
   and exact predicate variants).

Gold files are JSONL rows:
    {"document_id": ..., "entities": [{"name", "aliases", "type"}],
     "relations": [{"subject_name", "predicate", "object_name"}]}

Matching is by normalized name/alias overlap — deliberately simple and
deterministic so eval numbers are stable across runs.
"""

from __future__ import annotations

from typing import Any, Iterable

from backend.modules.ontology.foundry.records import DocumentExtraction, EntityRecord


def normalize_name(value: str) -> str:
    return " ".join(value.lower().replace(".", " ").replace(",", " ").split())


def snapshot_statistics(
    extractions: Iterable[DocumentExtraction],
    pairs: Iterable[dict[str, Any]],
    failures: int,
) -> dict[str, Any]:
    documents = 0
    records = 0
    mentions = 0
    aliases = 0
    relations = 0
    partial = 0
    for extraction in extractions:
        documents += 1
        if extraction.extraction_state == "partial":
            partial += 1
        relations += len(extraction.relations)
        for record in extraction.records:
            records += 1
            mentions += len(record.mentions)
            aliases += len(record.aliases)
    pair_total = 0
    pair_positive = 0
    pair_surfaces_differ = 0
    for pair in pairs:
        pair_total += 1
        if pair.get("pair_kind") == "positive":
            pair_positive += 1
            if pair.get("surfaces_differ"):
                pair_surfaces_differ += 1
    return {
        "documents": documents,
        "failed_documents": failures,
        "partial_documents": partial,
        "records": records,
        "relations": relations,
        "records_per_document": _ratio(records, documents),
        "aliases_per_record": _ratio(aliases, records),
        "mentions_per_record": _ratio(mentions, records),
        "pairs": pair_total,
        "positive_pairs": pair_positive,
        "positive_pairs_surfaces_differ_ratio": _ratio(pair_surfaces_differ, pair_positive),
    }


def evaluate_against_gold(
    extractions: Iterable[DocumentExtraction],
    gold_rows: Iterable[dict[str, Any]],
) -> dict[str, Any]:
    extractions_by_doc = {e.document_id: e for e in extractions}
    gold_entities = 0
    matched_entities = 0
    alias_hits = 0
    alias_total = 0
    consolidation_splits = 0
    gold_relations = 0
    relation_loose_hits = 0
    relation_exact_hits = 0
    documents_scored = 0

    for gold in gold_rows:
        extraction = extractions_by_doc.get(str(gold.get("document_id", "")))
        if extraction is None:
            continue
        documents_scored += 1
        record_alias_index = _record_alias_index(extraction.records)
        entity_to_record: dict[int, str | None] = {}
        for gold_index, entity in enumerate(gold.get("entities", [])):
            gold_entities += 1
            gold_names = _gold_name_set(entity)
            matched_records = {
                record_alias_index[name] for name in gold_names if name in record_alias_index
            }
            if matched_records:
                matched_entities += 1
                entity_to_record[gold_index] = sorted(matched_records)[0]
                if len(matched_records) > 1:
                    consolidation_splits += 1
            else:
                entity_to_record[gold_index] = None
            gold_aliases = {normalize_name(a) for a in entity.get("aliases", [])}
            alias_total += len(gold_aliases)
            if matched_records:
                extracted_names = _names_for_records(extraction.records, matched_records)
                alias_hits += len(gold_aliases & extracted_names)
        gold_name_to_record = {
            normalize_name(entity.get("name", "")): entity_to_record.get(index)
            for index, entity in enumerate(gold.get("entities", []))
        }
        extracted_relation_keys = _extracted_relation_keys(extraction)
        for relation in gold.get("relations", []):
            gold_relations += 1
            subject = gold_name_to_record.get(normalize_name(relation.get("subject_name", "")))
            obj = gold_name_to_record.get(normalize_name(relation.get("object_name", "")))
            if subject is None or obj is None:
                continue
            if (subject, obj) in extracted_relation_keys["loose"]:
                relation_loose_hits += 1
            predicate = normalize_name(relation.get("predicate", ""))
            if (subject, predicate, obj) in extracted_relation_keys["exact"]:
                relation_exact_hits += 1

    return {
        "documents_scored": documents_scored,
        "gold_entities": gold_entities,
        "entity_recall": _ratio(matched_entities, gold_entities),
        "alias_recall": _ratio(alias_hits, alias_total),
        "consolidation_splits": consolidation_splits,
        "gold_relations": gold_relations,
        "relation_recall_loose": _ratio(relation_loose_hits, gold_relations),
        "relation_recall_exact": _ratio(relation_exact_hits, gold_relations),
    }


def _record_alias_index(records: list[EntityRecord]) -> dict[str, str]:
    """Map every normalized name/alias to the record that carries it."""

    index: dict[str, str] = {}
    for record in records:
        for name in (record.canonical_name, *record.aliases):
            normalized = normalize_name(name)
            if normalized and normalized not in index:
                index[normalized] = record.record_id
    return index


def _names_for_records(records: list[EntityRecord], record_ids: set[str]) -> set[str]:
    names: set[str] = set()
    for record in records:
        if record.record_id in record_ids:
            names.add(normalize_name(record.canonical_name))
            names.update(normalize_name(alias) for alias in record.aliases)
    return names


def _extracted_relation_keys(
    extraction: DocumentExtraction,
) -> dict[str, set[tuple]]:
    loose: set[tuple] = set()
    exact: set[tuple] = set()
    for relation in extraction.relations:
        loose.add((relation.subject_record_id, relation.object_record_id))
        exact.add(
            (
                relation.subject_record_id,
                normalize_name(relation.predicate),
                relation.object_record_id,
            )
        )
    return {"loose": loose, "exact": exact}


def _gold_name_set(entity: dict[str, Any]) -> set[str]:
    names = {normalize_name(entity.get("name", ""))}
    names.update(normalize_name(alias) for alias in entity.get("aliases", []))
    names.discard("")
    return names


def _ratio(numerator: int, denominator: int) -> float:
    return round(numerator / denominator, 4) if denominator else 0.0


__all__ = [
    "evaluate_against_gold",
    "normalize_name",
    "snapshot_statistics",
]
