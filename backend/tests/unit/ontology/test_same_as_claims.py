from __future__ import annotations

from backend.modules.ontology.foundry.merge import merge_chunk_extractions
from backend.modules.ontology.foundry.records import DocumentExtraction
from backend.modules.ontology.foundry.records_schema import EntityRecord


def test_a_claim_carries_the_reason_the_reader_believed_it() -> None:
    """Consolidation used to be invisible; now it states its own evidence."""

    record = EntityRecord.model_validate(
        {
            "record_id": "r1",
            "canonical_name": "Rupert A. Mahlen",
            "entity_type": "person",
            "same_as": [
                {"name": "Mahlem", "basis": "OCR variant in the same distribution line"},
                {"name": "Mr. Mahlen", "basis": "referred to by surname throughout"},
            ],
        }
    )
    assert [c.name for c in record.same_as] == ["Mahlem", "Mr. Mahlen"]
    assert record.same_as[0].basis.startswith("OCR variant")


def test_a_bare_name_is_still_accepted_as_an_unsupported_claim() -> None:
    """Distilled students keep emitting the old shape while they are retrained.

    Dropping their output would lose real coreference judgment; admitting it
    without a basis keeps it visible as unsupported, which is what makes it
    reviewable.
    """

    record = EntityRecord.model_validate(
        {
            "record_id": "r1",
            "canonical_name": "Rupert A. Mahlen",
            "entity_type": "person",
            "same_as": ["Mahlem", {"name": "Mahan", "basis": "OCR variant"}],
        }
    )
    assert [(c.name, c.basis) for c in record.same_as] == [
        ("Mahlem", ""),
        ("Mahan", "OCR variant"),
    ]


def test_claim_objects_are_accepted_under_the_aliases_key() -> None:
    """Field names are the model's to get wrong; entities are not the price.

    The prompt asks for same_as and the model kept emitting the claim objects
    under `aliases`, which is typed list[str]. Sixty-four of sixty-six records
    in one document were dropped on that alone.
    """

    record = EntityRecord.model_validate(
        {
            "record_id": "r1",
            "canonical_name": "104-10122-10141.pdf",
            "entity_type": "information_artifact",
            "aliases": [
                "plain string form",
                {"name": "104-10122-10141", "basis": "document identifier in the header"},
            ],
        }
    )
    assert record.aliases == ["plain string form"]
    assert [(c.name, c.basis) for c in record.same_as] == [
        ("104-10122-10141", "document identifier in the header")
    ]


def test_the_merge_unions_claims_and_keeps_the_first_basis() -> None:
    """Two chunks asserting one identity is one claim, not two."""

    def _chunk(basis: str) -> DocumentExtraction:
        return DocumentExtraction(
            document_id="doc-1",
            extraction_state="complete",
            records=[
                EntityRecord.model_validate(
                    {
                        "record_id": "r1",
                        "canonical_name": "Rupert A. Mahlen",
                        "entity_type": "person",
                        "same_as": [{"name": "Mahlem", "basis": basis}],
                    }
                )
            ],
            relations=[],
            extractor={},
        )

    merged = merge_chunk_extractions(
        "doc-1",
        [_chunk("seen in chunk one"), _chunk("restated in chunk two")],
        extractor={"provider": "test"},
    )

    assert len(merged.records) == 1
    claims = merged.records[0].same_as
    assert [c.name for c in claims] == ["Mahlem"]
    assert claims[0].basis == "seen in chunk one"


def test_a_claim_name_lets_two_chunks_fold_into_one_record() -> None:
    """A chunk that only ever saw the short form still folds in.

    The merge matches on exact normalized names, so claim names have to count
    -- otherwise the same entity survives twice under different surfaces and
    resolution inherits a duplicate the document already resolved.
    """

    first = DocumentExtraction(
        document_id="doc-1",
        extraction_state="complete",
        records=[
            EntityRecord.model_validate(
                {
                    "record_id": "r1",
                    "canonical_name": "Rupert A. Mahlen",
                    "entity_type": "person",
                    "same_as": [{"name": "Mahlem", "basis": "OCR variant"}],
                }
            )
        ],
        relations=[],
        extractor={},
    )
    second = DocumentExtraction(
        document_id="doc-1",
        extraction_state="complete",
        records=[
            EntityRecord.model_validate(
                {"record_id": "r1", "canonical_name": "Mahlem", "entity_type": "person"}
            )
        ],
        relations=[],
        extractor={},
    )

    merged = merge_chunk_extractions("doc-1", [first, second], extractor={})
    assert len(merged.records) == 1
    assert merged.records[0].canonical_name == "Rupert A. Mahlen"


def test_any_list_field_tolerates_a_lone_item() -> None:
    """Three fields dropped records this way before it was treated as a class.

    salient_context as a string, mentions as a string, claim objects under the
    wrong key -- each fixed alone, and the next field failed the same way. The
    model has never read the schema.
    """

    record = EntityRecord.model_validate(
        {
            "record_id": "r1",
            "canonical_name": "Rolf L. Crosby",
            "entity_type": "person",
            "salient_context": "201 file request",
            "roles": "case officer",
            "mentions": {"surface": "Crosby", "context": "Crosby was assigned"},
            "same_as": {"name": "Rolf Crosby", "basis": "shortened form"},
        }
    )
    assert record.salient_context == ["201 file request"]
    assert record.roles == ["case officer"]
    assert [m.surface for m in record.mentions] == ["Crosby"]
    assert [c.name for c in record.same_as] == ["Rolf Crosby"]


def test_a_malformed_item_inside_a_list_still_fails() -> None:
    """Arity is the model's to slip on; content is the caller's to see."""

    import pytest
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        EntityRecord.model_validate(
            {
                "record_id": "r1",
                "canonical_name": "Rolf L. Crosby",
                "entity_type": "person",
                "mentions": [{"surface": {"nested": "wrong"}}],
            }
        )


def test_a_relation_to_a_roster_entity_survives_the_merge() -> None:
    """Cross-chunk relations are the whole point of carrying a roster.

    A later chunk cites an earlier entity by the id the roster showed it, not
    by a local rN. That used to resolve to nothing, so 101 relations on the
    archive corpus were dropped as 'unknown record ids' -- exactly the relations
    the roster exists to enable.
    """

    from backend.modules.ontology.foundry.records import RecordRelation
    from backend.modules.ontology.foundry.records_schema import roster_record_id

    first = DocumentExtraction(
        document_id="doc-1",
        extraction_state="complete",
        records=[
            EntityRecord.model_validate(
                {
                    "record_id": "r1",
                    "canonical_name": "Yarik Ivanovich NOLENKO",
                    "entity_type": "person",
                }
            )
        ],
        relations=[],
        extractor={},
    )
    later = DocumentExtraction(
        document_id="doc-1",
        extraction_state="complete",
        records=[
            EntityRecord.model_validate(
                {"record_id": "r1", "canonical_name": "Dorian MARSH", "entity_type": "person"}
            )
        ],
        relations=[
            RecordRelation.model_validate(
                {
                    "subject_record_id": "r1",
                    "predicate": "approached",
                    "object_record_id": roster_record_id("Yarik Ivanovich NOLENKO"),
                    "evidence_context": "approached U.S. Foreign Service Officer Dorian MARSH",
                }
            )
        ],
        extractor={},
    )

    merged = merge_chunk_extractions("doc-1", [first, later], extractor={})

    assert merged.unparsed_relations == []
    assert len(merged.relations) == 1
    names = {r.record_id: r.canonical_name for r in merged.records}
    relation = merged.relations[0]
    assert names[relation.subject_record_id] == "Dorian MARSH"
    assert names[relation.object_record_id] == "Yarik Ivanovich NOLENKO"


def _json_response(records: list[dict], relations: list[dict]) -> str:
    import json

    return json.dumps({"extraction_state": "complete", "records": records, "relations": relations})


def test_parse_keeps_a_relation_that_cites_a_roster_entity() -> None:
    """The parse step runs per chunk, before the merge can map roster ids home.

    Without the roster ids the relation is parked as an unknown endpoint and
    never reaches the merge that would resolve it.
    """

    from backend.modules.ontology.foundry.records import parse_extraction_response
    from backend.modules.ontology.foundry.records_schema import roster_record_id

    roster_id = roster_record_id("Yarik Ivanovich NOLENKO")
    raw = _json_response(
        [{"record_id": "r1", "canonical_name": "Dorian MARSH", "entity_type": "person"}],
        [
            {
                "subject_record_id": "r1",
                "predicate": "approached",
                "object_record_id": roster_id,
                "evidence_context": "approached Dorian MARSH",
            }
        ],
    )

    parked = parse_extraction_response(raw, document_id="d", extractor={})
    kept = parse_extraction_response(
        raw, document_id="d", extractor={}, roster_record_ids=frozenset({roster_id})
    )

    assert parked.relations == [] and len(parked.unparsed_relations) == 1
    assert len(kept.relations) == 1 and kept.unparsed_relations == []


def test_parse_still_parks_a_relation_citing_an_id_that_is_nowhere() -> None:
    from backend.modules.ontology.foundry.records import parse_extraction_response

    raw = _json_response(
        [{"record_id": "r1", "canonical_name": "Dorian MARSH", "entity_type": "person"}],
        [
            {
                "subject_record_id": "r1",
                "predicate": "approached",
                "object_record_id": "existing_somebody_never_listed",
                "evidence_context": "x",
            }
        ],
    )

    extraction = parse_extraction_response(
        raw, document_id="d", extractor={}, roster_record_ids=frozenset({"existing_other"})
    )

    assert extraction.relations == []
    assert len(extraction.unparsed_relations) == 1


def test_chunked_extraction_carries_a_cross_chunk_relation_through_parse_and_merge() -> None:
    """End to end through the real chunker, parser, and merge with a fake client."""

    from types import SimpleNamespace

    from backend.modules.ontology.foundry.chunked_extractor import extract_document_chunked
    from backend.modules.ontology.foundry.records_schema import roster_record_id

    responses = [
        _json_response(
            [{"record_id": "r1", "canonical_name": "Yarik NOLENKO", "entity_type": "person"}], []
        ),
        _json_response(
            [{"record_id": "r1", "canonical_name": "Dorian MARSH", "entity_type": "person"}],
            [
                {
                    "subject_record_id": "r1",
                    "predicate": "approached",
                    "object_record_id": roster_record_id("Yarik NOLENKO"),
                    "evidence_context": "approached Dorian MARSH",
                }
            ],
        ),
    ]
    calls: list[dict] = []

    def create(**request: object) -> SimpleNamespace:
        calls.append(request)
        message = SimpleNamespace(content=responses[len(calls) - 1])
        return SimpleNamespace(choices=[SimpleNamespace(message=message, finish_reason="stop")])

    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    text = "Nolenko defected.\n\n" + ("Filler sentence. " * 200) + "\n\nMarsh was approached."

    merged = extract_document_chunked(
        client,
        lambda value: len(value.split()),
        model="m",
        document_id="doc",
        text=text,
        provider="p",
        max_chunk_tokens=210,
    )

    assert len(calls) == 2
    assert merged.unparsed_relations == []
    names = {r.record_id: r.canonical_name for r in merged.records}
    assert len(merged.relations) == 1
    relation = merged.relations[0]
    assert names[relation.subject_record_id] == "Dorian MARSH"
    assert names[relation.object_record_id] == "Yarik NOLENKO"
