from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from backend.models.knowledge.entities import Entity
from backend.modules.assets import AssetKind
from backend.modules.ontology.entity_source_extraction import (
    MAX_SOURCE_UNIT_CHARS,
    SOURCE_FRAGMENT_OVERLAP_CHARS,
    EntitySourceExtractionCancelled,
    EntitySourceExtractionError,
    _complete_fragments,
    _datatable_where,
    _evidence_locator,
    _extract_complete_fragment,
    _extract_facts_for_fragment,
)

pytestmark = pytest.mark.unit


def test_complete_fragments_preserves_every_character_without_truncation() -> None:
    value = "x" * (MAX_SOURCE_UNIT_CHARS * 2 + 17)

    fragments = _complete_fragments(value)

    coverage = [False] * len(value)
    for fragment, offset in fragments:
        for index in range(offset, offset + len(fragment)):
            coverage[index] = True
    assert all(coverage)
    assert [offset for _fragment, offset in fragments] == [
        0,
        MAX_SOURCE_UNIT_CHARS - SOURCE_FRAGMENT_OVERLAP_CHARS,
        2 * (MAX_SOURCE_UNIT_CHARS - SOURCE_FRAGMENT_OVERLAP_CHARS),
    ]


def test_document_evidence_locator_points_to_exact_quote_offsets() -> None:
    locator = _evidence_locator(
        AssetKind.DOCUMENT,
        {"chunk_id": "cccccccc-0000-4000-8000-000000000021", "start_offset": 40},
        start_offset=7,
        end_offset=19,
    )

    assert locator == {
        "chunk_id": "cccccccc-0000-4000-8000-000000000021",
        "start_offset": 47,
        "end_offset": 59,
    }


def test_datatable_identity_locator_uses_bound_values() -> None:
    where, params = _datatable_where(
        {"identity": {"school": "Wisconsin", "season": "2024-25"}},
        {"school", "season"},
    )

    assert where == '"school" = :identity_0 AND "season" = :identity_1'
    assert params == {"identity_0": "Wisconsin", "identity_1": "2024-25"}


def test_datatable_identity_locator_rejects_unknown_columns() -> None:
    with pytest.raises(EntitySourceExtractionError, match="unknown datatable identity column"):
        _datatable_where({"identity": {"not_a_column": "value"}}, {"school"})


def test_openai_compatible_extractor_accepts_fenced_json(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    response = SimpleNamespace(
        choices=[
            SimpleNamespace(
                finish_reason="stop",
                message=SimpleNamespace(
                    content=(
                        "```json\n"
                        '{"facts":[{"property_name":"role","value":"Coach",'
                        '"evidence":"Coach","confidence":0.98}]}\n'
                        "```"
                    )
                ),
            )
        ]
    )
    client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=lambda **_request: response))
    )
    monkeypatch.setattr(
        "backend.core.llm.dispatch.get_active_agent",
        lambda _session: SimpleNamespace(provider="custom", model="test-model"),
    )
    monkeypatch.setattr("backend.core.llm.client.make_sync_chat_client", lambda _agent: client)
    monkeypatch.setattr(
        "backend.modules.ontology.foundry.extractor._record_token_usage",
        lambda **_kwargs: None,
    )

    facts = _extract_facts_for_fragment(
        SimpleNamespace(),
        entity=Entity(
            id=uuid.uuid4(),
            project_id=uuid.uuid4(),
            entity_type="person",
            canonical_name="Pat Example",
        ),
        text_value="Pat Example is a Coach.",
    )

    assert facts.facts[0].property_name == "role"


def test_extractor_rejects_truncated_provider_output(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    response = SimpleNamespace(
        choices=[
            SimpleNamespace(
                finish_reason="length",
                message=SimpleNamespace(content='{"facts": ['),
            )
        ]
    )
    client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=lambda **_request: response))
    )
    monkeypatch.setattr(
        "backend.core.llm.dispatch.get_active_agent",
        lambda _session: SimpleNamespace(provider="custom", model="test-model"),
    )
    monkeypatch.setattr("backend.core.llm.client.make_sync_chat_client", lambda _agent: client)
    monkeypatch.setattr(
        "backend.modules.ontology.foundry.extractor._record_token_usage",
        lambda **_kwargs: None,
    )

    with pytest.raises(EntitySourceExtractionError, match="output was truncated"):
        _extract_facts_for_fragment(
            SimpleNamespace(),
            entity=Entity(
                id=uuid.uuid4(),
                project_id=uuid.uuid4(),
                entity_type="person",
                canonical_name="Pat Example",
            ),
            text_value="Pat Example is a Coach.",
        )


def test_extraction_checks_cancellation_before_model_call() -> None:
    with pytest.raises(EntitySourceExtractionCancelled):
        _extract_complete_fragment(
            SimpleNamespace(),
            entity=Entity(
                id=uuid.uuid4(),
                project_id=uuid.uuid4(),
                entity_type="person",
                canonical_name="Pat Example",
            ),
            text_value="Pat Example is a Coach.",
            source_offset=0,
            cancel_requested=lambda: True,
        )
