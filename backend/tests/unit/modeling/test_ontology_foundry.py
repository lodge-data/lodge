"""Foundry: extraction contract, coref pairs, snapshots, extractor runner."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from backend.modules.ontology.foundry.coref_pairs import coref_pairs_for_extraction
from backend.modules.ontology.foundry.datasets import (
    read_jsonl,
    verify_snapshot,
    write_jsonl,
    write_snapshot_manifest,
)
from backend.modules.ontology.foundry.extractor import extract_document
from backend.modules.ontology.foundry.records import (
    ENTITY_RECORD_PROMPT_VERSION,
    DocumentExtraction,
    ExtractionOutputTruncatedError,
    entity_record_response_schema,
    entity_record_system_prompt,
    parse_extraction_response,
)

_RESPONSE = {
    "extraction_state": "complete",
    "notes": "",
    "records": [
        {
            "record_id": "r1",
            "canonical_name": "Mark Millbrook, M.D.",
            "entity_type": "person",
            "aliases": ["Dr. Mark", "Dr. M", "the deponent"],
            "same_as": [
                {"name": "Dr. M", "basis": "signature block gives Dr. M as Mark Millbrook, M.D."},
                {"name": "Dr. Mark", "basis": "same signature block"},
            ],
            "roles": ["deponent"],
            "attributes": {"specialty": "orthopedics"},
            "mentions": [
                {"surface": "Dr. M", "context": "Dr. M testified that the surgery"},
                {
                    "surface": "Mark Millbrook, M.D.",
                    "context": "Mark Millbrook, M.D. was retained as",
                },
            ],
            "salient_context": ["case 22-cv-1234"],
        },
        {
            "record_id": "r2",
            "canonical_name": "Acme Health",
            "entity_type": "organization",
            "aliases": ["Acme"],
            "roles": [],
            "attributes": {},
            "mentions": [{"surface": "Acme Health", "context": "employed by Acme Health since"}],
            "salient_context": [],
        },
    ],
    "relations": [
        {
            "subject_record_id": "r1",
            "predicate": "employed_by",
            "object_record_id": "r2",
            "polarity": "asserted",
            "qualifiers": {"start": "2019"},
            "evidence_context": "employed by Acme Health since 2019",
        }
    ],
}


def _extraction() -> DocumentExtraction:
    return parse_extraction_response(
        json.dumps(_RESPONSE),
        document_id="doc-1",
        extractor={"provider": "test", "model": "fake", "prompt_version": "er-v1"},
    )


def test_parse_extraction_response_round_trips_and_strips_fences() -> None:
    fenced = "```json\n" + json.dumps(_RESPONSE) + "\n```"

    extraction = parse_extraction_response(
        fenced, document_id="doc-1", extractor={"provider": "test"}
    )

    assert extraction.document_id == "doc-1"
    assert extraction.records[0].aliases == ["Dr. Mark", "Dr. M", "the deponent"]
    assert extraction.relations[0].predicate == "employed_by"
    assert extraction.relation_endpoint_ids_valid()


def test_parse_extraction_response_tolerates_leading_reasoning_tag() -> None:
    raw = "<think>\n\n</think>\n" + json.dumps(_RESPONSE)

    extraction = parse_extraction_response(raw, document_id="doc-1", extractor={})

    assert extraction.extraction_state == "complete"
    assert [record.canonical_name for record in extraction.records] == [
        "Mark Millbrook, M.D.",
        "Acme Health",
    ]


def test_parse_extraction_response_rejects_truncated_json() -> None:
    first_record = _RESPONSE["records"][0]
    second_record = _RESPONSE["records"][1]
    raw = (
        "<think>\n\n</think>\n"
        '{"extraction_state":"complete","notes":"","records":['
        + json.dumps(first_record)
        + ","
        + json.dumps(second_record)[:80]
    )

    with pytest.raises(ExtractionOutputTruncatedError):
        parse_extraction_response(raw, document_id="doc-1", extractor={})


def test_parse_extraction_response_accepts_observed_entities_key_drift() -> None:
    payload = {
        "extraction_state": "complete",
        "notes": "",
        "entities": _RESPONSE["records"],
        "relationships": _RESPONSE["relations"],
    }

    extraction = parse_extraction_response(json.dumps(payload), document_id="doc-1", extractor={})

    assert len(extraction.records) == 2
    assert len(extraction.relations) == 1


def test_parse_extraction_response_lifts_observed_nested_entity_relations() -> None:
    entities = [dict(record) for record in _RESPONSE["records"]]
    entities[0]["relations"] = [_RESPONSE["relations"][0]]
    payload = {
        "extraction_state": "complete",
        "notes": "",
        "entities": entities,
    }

    extraction = parse_extraction_response(json.dumps(payload), document_id="doc-1", extractor={})

    assert len(extraction.records) == 2
    assert len(extraction.relations) == 1


def test_parse_extraction_response_drops_unknown_relation_endpoints() -> None:
    payload = dict(_RESPONSE)
    payload["relations"] = [{**_RESPONSE["relations"][0], "object_record_id": "r99"}]

    extraction = parse_extraction_response(json.dumps(payload), document_id="doc-1", extractor={})

    # The records are intact and usable; only the dangling relation is lost.
    assert len(extraction.records) == len(_RESPONSE["records"])
    assert extraction.relations == []
    assert "unknown record ids" in extraction.notes


def test_parse_extraction_response_accepts_teacher_field_drift() -> None:
    """gpt-5.5 emits subject/object endpoint keys, extraction_note, and extra
    top-level fields; none of that may cost the document its records."""

    payload = {
        "extraction_state": "complete",
        "extraction_note": "listing truncated at the end",
        "salient_context": ["Parish Finder | Diocese of Eastmere"],
        "records": [
            {
                "record_id": "ent_001",
                "canonical_name": "Diocese of Eastmere",
                "entity_type": "organization",
                "aliases": [],
                "mentions": [{"surface": "Diocese of Eastmere", "context": "..."}],
                "extra_model_field": "ignored",
            },
            {
                "record_id": "ent_002",
                "canonical_name": "Bishop Orlan J. Fennick",
                "entity_type": "person",
            },
        ],
        "relations": [
            {
                "subject": "ent_002",
                "predicate": "leads",
                "object": "ent_001",
                "evidence_context": "Bishop Orlan J. Fennick leads the Diocese of Eastmere.",
            }
        ],
    }

    extraction = parse_extraction_response(json.dumps(payload), document_id="doc-1", extractor={})

    assert [r.canonical_name for r in extraction.records] == [
        "Diocese of Eastmere",
        "Bishop Orlan J. Fennick",
    ]
    assert len(extraction.relations) == 1
    assert extraction.relations[0].subject_record_id == "ent_002"
    assert extraction.relations[0].object_record_id == "ent_001"
    assert "listing truncated" in extraction.notes


def test_parse_extraction_response_accepts_surface_form_mention_key() -> None:
    """gpt-5.5 emits mentions keyed `surface_form` (not `surface`). Because
    `surface` was required with no alias and extra keys are ignored, every such
    record - and every relation referencing it - was silently dropped as
    malformed. The alias must keep the record (regression: entity-valued-field
    bios lost their whole extraction to this rename)."""

    payload = {
        "extraction_state": "complete",
        "records": [
            {
                "record_id": "ent_001",
                "canonical_name": "Fr. Odo Brannick",
                "entity_type": "person",
                "mentions": [{"surface_form": "Fr. Odo Brannick", "context": "Meet Fr. Odo..."}],
            },
            {
                "record_id": "ent_002",
                "canonical_name": "University of Notre Dame",
                "entity_type": "organization",
                "mentions": [
                    {"surface_form": "University of Notre Dame", "context": "attended..."}
                ],
            },
        ],
        "relations": [
            {
                "subject": "ent_001",
                "predicate": "attended",
                "object": "ent_002",
                "evidence_context": "I attended the University of Notre Dame.",
            }
        ],
    }

    extraction = parse_extraction_response(json.dumps(payload), document_id="doc-1", extractor={})

    assert [r.canonical_name for r in extraction.records] == [
        "Fr. Odo Brannick",
        "University of Notre Dame",
    ]
    assert extraction.records[0].mentions[0].surface == "Fr. Odo Brannick"
    assert len(extraction.relations) == 1
    assert "malformed" not in extraction.notes


def test_parse_extraction_response_drops_malformed_items_not_document() -> None:
    payload = dict(_RESPONSE)
    payload["records"] = [
        *_RESPONSE["records"],
        {"canonical_name": "No record id or type"},
    ]

    extraction = parse_extraction_response(json.dumps(payload), document_id="doc-1", extractor={})

    assert len(extraction.records) == len(_RESPONSE["records"])
    assert extraction.extraction_state == "partial"
    assert "dropped 1 malformed record(s)" in extraction.notes


def test_parse_extraction_response_normalizes_polarity_synonyms() -> None:
    """gpt-5.5 emits polarity 'affirmed'; a synonym must never cost a relation
    (observed live: 44/44 relations dropped over this one word)."""

    payload = dict(_RESPONSE)
    payload["relations"] = [
        {
            "subject": _RESPONSE["records"][0]["record_id"],
            "predicate": "is_located_in",
            "object": _RESPONSE["records"][1]["record_id"],
            "evidence_context": "It is located within the diocese.",
            "polarity": "affirmed",
        },
        {
            "subject": _RESPONSE["records"][0]["record_id"],
            "predicate": "is_part_of",
            "object": _RESPONSE["records"][1]["record_id"],
            "polarity": "some-novel-hedge",
        },
    ]

    extraction = parse_extraction_response(json.dumps(payload), document_id="doc-1", extractor={})

    assert len(extraction.relations) == 2
    assert extraction.relations[0].polarity == "asserted"
    assert extraction.relations[1].polarity == "uncertain"
    assert extraction.unparsed_relations == []


def test_parse_failures_are_parked_not_lost() -> None:
    """Never-drop: items that fail validation are carried verbatim on the
    extraction (with a reason) so persistence can park them for later re-parse."""

    payload = dict(_RESPONSE)
    payload["records"] = [
        *_RESPONSE["records"],
        {"canonical_name": "No record id or type"},
    ]
    payload["relations"] = [
        {
            "subject": _RESPONSE["records"][0]["record_id"],
            "predicate": "mentions",
            "object": ["r-list-not-a-string"],
        }
    ]

    extraction = parse_extraction_response(json.dumps(payload), document_id="doc-1", extractor={})

    assert len(extraction.unparsed_records) == 1
    assert extraction.unparsed_records[0]["item"]["canonical_name"] == ("No record id or type")
    assert "reason" in extraction.unparsed_records[0]
    assert len(extraction.unparsed_relations) == 1
    assert extraction.unparsed_relations[0]["item"]["predicate"] == "mentions"


def test_response_schema_excludes_provenance_fields() -> None:
    schema = entity_record_response_schema()

    assert set(schema["required"]) == {
        "records",
        "relations",
        "extraction_state",
        "notes",
    }
    assert "document_id" not in schema["properties"]
    assert "extractor" not in schema["properties"]
    assert schema["additionalProperties"] is False


def test_system_prompt_is_byte_stable_for_caching() -> None:
    assert entity_record_system_prompt() == entity_record_system_prompt()
    assert "CONSOLIDATE" in entity_record_system_prompt()


def test_coref_pairs_yield_positives_and_hard_negatives() -> None:
    pairs = list(coref_pairs_for_extraction(_extraction()))

    # The fixture record states a basis for its consolidation, so it is
    # trustworthy as a training label.
    positives = [p for p in pairs if p["pair_kind"] == "positive"]
    negatives = [p for p in pairs if p["pair_kind"] == "hard_negative"]
    assert positives, "same-record mentions must yield positive pairs"
    assert all(p["anchor"]["record_id"] == p["other"]["record_id"] for p in positives)
    assert positives[0]["surfaces_differ"] is True
    assert negatives, "cross-record mentions must yield hard negatives"
    assert all(p["anchor"]["record_id"] != p["other"]["record_id"] for p in negatives)
    # Deterministic: same input, same output order.
    assert pairs == list(coref_pairs_for_extraction(_extraction()))


def test_coref_pairs_skip_a_consolidation_with_no_stated_basis() -> None:
    """An unsupported fusion must not become a positive training label.

    A positive pair teaches the blocking encoder that two surfaces are one
    entity. Mined from a record that merged differing surfaces for no stated
    reason, one document's mistake becomes a permanent bias.
    """

    payload = json.loads(json.dumps(_RESPONSE))
    payload["records"][0].pop("same_as")
    extraction = parse_extraction_response(
        json.dumps(payload), document_id="doc-1", extractor={"provider": "test"}
    )

    pairs = list(coref_pairs_for_extraction(extraction))
    assert [p for p in pairs if p["pair_kind"] == "positive"] == []
    # Hard negatives are unaffected: those assert difference, not identity.
    assert [p for p in pairs if p["pair_kind"] == "hard_negative"]


def test_snapshot_write_and_verify_detects_tampering(tmp_path: Path) -> None:
    rows = [{"a": 1}, {"a": 2}]
    files = {"data.jsonl": write_jsonl(tmp_path / "data.jsonl", iter(rows))}
    write_snapshot_manifest(
        tmp_path,
        files=files,
        prompt_version=ENTITY_RECORD_PROMPT_VERSION,
        provenance={"provider": "test"},
    )

    manifest = verify_snapshot(tmp_path)
    assert manifest["files"]["data.jsonl"]["rows"] == 2
    assert list(read_jsonl(tmp_path / "data.jsonl")) == rows

    (tmp_path / "data.jsonl").write_text('{"a": 1}\n{"a": 3}\n')
    with pytest.raises(ValueError, match="hash mismatch"):
        verify_snapshot(tmp_path)


class _FakeClient:
    def __init__(
        self,
        content: str | Exception,
        *,
        finish_reason: str | None = None,
        usage: Any = None,
    ):
        self._content = content
        self._finish_reason = finish_reason
        self._usage = usage
        self.requests: list[dict] = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.requests.append(kwargs)
        if isinstance(self._content, Exception):
            raise self._content
        message = SimpleNamespace(content=self._content)
        return SimpleNamespace(
            choices=[
                SimpleNamespace(
                    message=message,
                    finish_reason=self._finish_reason,
                )
            ],
            usage=self._usage,
        )


def test_extract_document_success_stamps_provenance() -> None:
    client = _FakeClient(json.dumps(_RESPONSE))

    extraction = extract_document(
        client,
        model="fake-model",
        document_id="doc-9",
        text="some document text",
        provider="openai-compatible",
    )

    assert extraction.extraction_state == "complete"
    assert extraction.extractor["provider"] == "openai-compatible"
    assert extraction.extractor["prompt_version"] == ENTITY_RECORD_PROMPT_VERSION
    sent = client.requests[0]
    assert sent["messages"][0]["role"] == "system"
    assert "response_format" not in sent
    assert "max_tokens" not in sent


def test_extract_document_failure_is_categorical() -> None:
    client = _FakeClient(RuntimeError("connection reset"))

    extraction = extract_document(
        client,
        model="fake-model",
        document_id="doc-9",
        text="text",
        provider="openai-compatible",
    )

    assert extraction.extraction_state == "failed"
    assert "connection reset" in extraction.notes
    assert extraction.records == []


def test_extract_document_rejects_provider_output_cutoff() -> None:
    client = _FakeClient(
        json.dumps(_RESPONSE),
        finish_reason="length",
    )

    extraction = extract_document(
        client,
        model="fake-model",
        document_id="doc-9",
        text="text",
        provider="openai-compatible",
    )

    assert extraction.extraction_state == "failed"
    assert extraction.extractor["failure_kind"] == "output_truncated"
    assert extraction.records == []


def test_extract_document_refuses_to_truncate_input() -> None:
    client = _FakeClient(json.dumps(_RESPONSE))

    extraction = extract_document(
        client,
        model="fake-model",
        document_id="doc-9",
        text="x" * 100,
        provider="openai-compatible",
        max_document_chars=10,
    )

    assert extraction.extraction_state == "failed"
    assert extraction.extractor["failure_kind"] == "input_exceeds_call_limit"
    assert client.requests == []


def test_extract_cli_end_to_end_with_resume(tmp_path: Path, monkeypatch) -> None:
    import backend.scripts.ontology.ontology_entity_record_extract as cli

    input_path = tmp_path / "docs.jsonl"
    write_jsonl(
        input_path,
        iter(
            [
                {"id": "doc-1", "text": "Dr. M testified. Mark Millbrook, M.D. was retained."},
                {"id": "doc-2", "text": "Acme Health employed the deponent."},
            ]
        ),
    )
    out_dir = tmp_path / "snapshot"
    monkeypatch.setattr(cli, "make_chat_client", lambda args: _FakeClient(json.dumps(_RESPONSE)))
    monkeypatch.setenv("FAKE_KEY", "test")

    code = cli.main(
        [
            "--input",
            str(input_path),
            "--output",
            str(out_dir),
            "--provider",
            "openai-compatible",
            "--api-key-env",
            "FAKE_KEY",
            "--model",
            "fake-model",
            "--concurrency",
            "2",
        ]
    )

    assert code == 0
    manifest = verify_snapshot(out_dir)
    assert manifest["files"]["extractions.jsonl"]["rows"] == 2
    assert manifest["files"]["coref_pairs.jsonl"]["rows"] > 0
    assert manifest["provenance"]["model"] == "fake-model"

    # Resume: a second run skips both documents and leaves counts unchanged.
    code = cli.main(
        [
            "--input",
            str(input_path),
            "--output",
            str(out_dir),
            "--provider",
            "openai-compatible",
            "--api-key-env",
            "FAKE_KEY",
            "--model",
            "fake-model",
        ]
    )
    assert code == 0
    assert verify_snapshot(out_dir)["files"]["extractions.jsonl"]["rows"] == 2


def test_attribute_values_coerce_instead_of_failing_the_document() -> None:
    """Smaller models sometimes nest structures where the contract asks
    for a string attribute; the value is serialized, not fatal."""

    from backend.modules.ontology.foundry.records import EntityRecord

    record = EntityRecord(
        record_id="r1",
        canonical_name="Jasper Welby",
        entity_type="person",
        attributes={
            "position": "QB",
            "social_media": {"instagram": "@jw", "tiktok": "@jw2"},
            "jersey_number": 12,
        },
    )

    assert record.attributes["position"] == "QB"
    assert record.attributes["social_media"] == '{"instagram": "@jw", "tiktok": "@jw2"}'
    assert record.attributes["jersey_number"] == "12"


def test_relation_qualifier_values_coerce_like_attributes() -> None:
    """An int year (or any scalar) in qualifiers serializes; it must not
    fail the document."""

    from backend.modules.ontology.foundry.records import RecordRelation

    relation = RecordRelation(
        subject_record_id="r1",
        predicate="committed_to",
        object_record_id="r2",
        qualifiers={"year": 2016, "role": "quarterback"},
    )

    assert relation.qualifiers == {"year": "2016", "role": "quarterback"}


def test_record_level_relations_are_lifted_to_document() -> None:
    """A model nesting relations inside a record must not fail validation.

    Regression: 'records.N.relations Extra inputs are not permitted'
    failed ~3% of paid teacher extractions over a placement quirk.
    """

    from backend.modules.ontology.foundry.records import DocumentExtraction

    extraction = DocumentExtraction.model_validate(
        {
            "document_id": "doc-1",
            "records": [
                {
                    "record_id": "r1",
                    "canonical_name": "Garrin Pattlow",
                    "entity_type": "person",
                    "relations": [
                        {
                            "subject_record_id": "",
                            "predicate": "coaches",
                            "object_record_id": "r2",
                        }
                    ],
                },
                {
                    "record_id": "r2",
                    "canonical_name": "TCU",
                    "entity_type": "sports_team",
                },
            ],
            "relations": [
                {
                    "subject_record_id": "r1",
                    "predicate": "employed_by",
                    "object_record_id": "r2",
                }
            ],
        }
    )

    assert all(not record.relations for record in extraction.records)
    assert {(r.subject_record_id, r.predicate) for r in extraction.relations} == {
        ("r1", "employed_by"),
        ("r1", "coaches"),  # empty subject defaulted to the carrying record
    }
    assert extraction.relation_endpoint_ids_valid()


def test_extract_document_includes_source_header() -> None:
    """Title + source URL anchor extraction (same-name disambiguation across
    sources); the header leads the message.

    The document id is deliberately absent: it used to head the message and
    the model read it as content, emitting the raw UUID as an entity record.
    """
    import json
    from types import SimpleNamespace

    from backend.modules.ontology.foundry.extractor import extract_document

    captured: dict = {}

    class _Client:
        class chat:  # noqa: N801 - mirrors the OpenAI client shape
            class completions:  # noqa: N801
                @staticmethod
                def create(**request):
                    captured.update(request)
                    payload = {
                        "extraction_state": "complete",
                        "notes": "",
                        "records": [],
                        "relations": [],
                    }
                    return SimpleNamespace(
                        choices=[
                            SimpleNamespace(message=SimpleNamespace(content=json.dumps(payload)))
                        ]
                    )

    extract_document(
        _Client(),
        model="fake",
        document_id="doc-1",
        text="body text",
        provider="test",
        source_header="Title: St. James | Diocese of Eastmere\nSource URL: https://example.org/parish\n",
    )
    user_message = captured["messages"][1]["content"]
    assert "doc-1" not in user_message
    assert "Document id" not in user_message
    assert user_message.startswith("Title: St. James | Diocese of Eastmere\n")
    assert "Title: St. James | Diocese of Eastmere\n" in user_message
    assert "Source URL: https://example.org/parish\n" in user_message
    assert user_message.index("Title:") < user_message.index("---\n")


def _capture_usage(monkeypatch) -> list[dict]:
    recorded: list[dict] = []
    monkeypatch.setattr(
        "backend.core.ops.token_usage.record_usage_background",
        lambda **kwargs: recorded.append(kwargs),
    )
    return recorded


def test_extract_document_records_token_usage(monkeypatch) -> None:
    """Extraction spend must reach the ledger the budget breaker reads."""

    recorded = _capture_usage(monkeypatch)
    client = _FakeClient(
        json.dumps(_RESPONSE),
        usage=SimpleNamespace(
            prompt_tokens=1200,
            completion_tokens=340,
            prompt_tokens_details=SimpleNamespace(cached_tokens=200),
        ),
    )

    extraction = extract_document(
        client,
        model="fake-model",
        document_id="doc-usage",
        text="some document text",
        provider="openai-compatible",
    )

    assert extraction.extraction_state == "complete"
    assert len(recorded) == 1
    assert recorded[0]["provider"] == "openai-compatible"
    assert recorded[0]["model_id"] == "fake-model"
    assert recorded[0]["input_tokens"] == 1200
    assert recorded[0]["output_tokens"] == 340
    assert recorded[0]["cached_input_tokens"] == 200


def test_extract_document_records_usage_when_parsing_fails(monkeypatch) -> None:
    """Tokens are spent whether or not the response parses."""

    recorded = _capture_usage(monkeypatch)
    client = _FakeClient(
        "not json at all",
        usage=SimpleNamespace(prompt_tokens=90, completion_tokens=5),
    )

    extraction = extract_document(
        client,
        model="fake-model",
        document_id="doc-bad",
        text="text",
        provider="openai-compatible",
    )

    assert extraction.extraction_state == "failed"
    assert len(recorded) == 1
    assert recorded[0]["input_tokens"] == 90


def test_extract_document_without_usage_records_nothing(monkeypatch) -> None:
    recorded = _capture_usage(monkeypatch)
    client = _FakeClient(json.dumps(_RESPONSE), usage=None)

    extraction = extract_document(
        client,
        model="fake-model",
        document_id="doc-no-usage",
        text="text",
        provider="openai-compatible",
    )

    assert extraction.extraction_state == "complete"
    assert recorded == []


def test_extract_document_survives_usage_accounting_failure(monkeypatch) -> None:
    """Accounting must never fail an extraction."""

    def _boom(**_kwargs):
        raise RuntimeError("ledger unavailable")

    monkeypatch.setattr("backend.core.ops.token_usage.record_usage_background", _boom)
    client = _FakeClient(
        json.dumps(_RESPONSE),
        usage=SimpleNamespace(prompt_tokens=10, completion_tokens=2),
    )

    extraction = extract_document(
        client,
        model="fake-model",
        document_id="doc-ledger-down",
        text="text",
        provider="openai-compatible",
    )

    assert extraction.extraction_state == "complete"
