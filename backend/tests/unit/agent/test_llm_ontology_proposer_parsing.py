"""Provider response parsing coverage for the LLM ontology proposer."""

from __future__ import annotations

import asyncio

import pytest

import backend.modules.ontology.llm_proposers.service as llm_proposer
from backend.tests.unit.agent.llm_ontology_proposer_test_helpers import (
    _COINGECKO_COLUMNS,
    _datatable,
    _profile,
    _stub_agent,
    _stub_complete,
    _stub_read_rows,
)

pytestmark = pytest.mark.unit


def test_strips_markdown_fence_around_json(monkeypatch: pytest.MonkeyPatch) -> None:
    """Some providers ignore the response_format flag and wrap JSON in
    triple-backticks. The parser must unwrap rather than failing."""
    _stub_agent(monkeypatch)
    _stub_read_rows(monkeypatch, [{"coin_id": "bitcoin"}])
    _stub_complete(
        monkeypatch,
        """```json
        {
          "entity_type": "obs",
          "display_name": "Obs",
          "identity_columns": ["coin_id"],
          "name_column": null,
          "property_mappings": []
        }
        ```""",
    )

    config, reason = asyncio.run(
        llm_proposer.propose_mapping_via_llm(
            session=None,  # type: ignore[arg-type]
            datatable=_datatable(),
            profile=_profile(_COINGECKO_COLUMNS),
            existing_entity_types=[],
        )
    )
    assert config is not None
    assert reason is None
    assert config["entity_type"] == "obs"


def test_extracts_json_from_conversational_prefix(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """MiniMax (and many other OpenAI-compat providers) ignore
    ``response_format=json_object`` and prefix the JSON with
    'Sure, here's the mapping:'. The parser must brace-balance scan
    past the prose rather than failing the call."""
    _stub_agent(monkeypatch)
    _stub_read_rows(monkeypatch, [{"coin_id": "bitcoin"}])
    _stub_complete(
        monkeypatch,
        "Sure! Here is the mapping you asked for:\n\n"
        '{"entity_type": "obs", "display_name": "Obs", '
        '"identity_columns": ["coin_id"], "name_column": null, '
        '"property_mappings": []}\n\n'
        "Let me know if you want to adjust the property types.",
    )

    config, reason = asyncio.run(
        llm_proposer.propose_mapping_via_llm(
            session=None,  # type: ignore[arg-type]
            datatable=_datatable(),
            profile=_profile(_COINGECKO_COLUMNS),
            existing_entity_types=[],
        )
    )
    assert config is not None, reason
    assert reason is None
    assert config["entity_type"] == "obs"


def test_extracts_json_from_fenced_block_with_surrounding_prose(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Markdown fence with text before/after -- the previous regex
    required the whole response to BE the fence (^...$), so this
    common shape failed."""
    _stub_agent(monkeypatch)
    _stub_read_rows(monkeypatch, [{"coin_id": "bitcoin"}])
    _stub_complete(
        monkeypatch,
        "Here's what I'd propose:\n\n```json\n"
        '{"entity_type": "obs", "display_name": "Obs", '
        '"identity_columns": ["coin_id"], "name_column": null, '
        '"property_mappings": []}'
        "\n```\n\nThe identity column is coin_id because…",
    )

    config, reason = asyncio.run(
        llm_proposer.propose_mapping_via_llm(
            session=None,  # type: ignore[arg-type]
            datatable=_datatable(),
            profile=_profile(_COINGECKO_COLUMNS),
            existing_entity_types=[],
        )
    )
    assert config is not None, reason
    assert reason is None


def test_brace_balance_scan_ignores_braces_inside_strings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The brace scan must not stop at a ``}`` inside a string literal
    -- a property description like ``"contains a } char"`` would
    otherwise truncate the extracted object and fail to parse."""
    _stub_agent(monkeypatch)
    _stub_read_rows(monkeypatch, [{"coin_id": "bitcoin"}])
    _stub_complete(
        monkeypatch,
        "Note: the description contains a literal } char.\n"
        '{"entity_type": "obs", "display_name": "Obs with } literal", '
        '"identity_columns": ["coin_id"], "name_column": null, '
        '"property_mappings": []}',
    )

    config, reason = asyncio.run(
        llm_proposer.propose_mapping_via_llm(
            session=None,  # type: ignore[arg-type]
            datatable=_datatable(),
            profile=_profile(_COINGECKO_COLUMNS),
            existing_entity_types=[],
        )
    )
    assert config is not None, reason
    assert reason is None
    assert "} literal" in config["display_name"]


def test_still_falls_back_when_no_json_object_present(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A response with no ``{`` at all must still produce a clean
    fallback rather than crashing the brace scan."""
    _stub_agent(monkeypatch)
    _stub_read_rows(monkeypatch, [{"coin_id": "bitcoin"}])
    _stub_complete(monkeypatch, "I cannot generate a mapping for this table.")

    config, reason = asyncio.run(
        llm_proposer.propose_mapping_via_llm(
            session=None,  # type: ignore[arg-type]
            datatable=_datatable(),
            profile=_profile(_COINGECKO_COLUMNS),
            existing_entity_types=[],
        )
    )
    assert config is None
    assert reason is not None
    assert "non-JSON" in reason


def test_brace_scan_handles_escaped_quote_before_brace(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    r"""``"\""`` inside a string literal must NOT be read as the
    string ending. If the scanner mishandled the escape, it would
    treat the quote-before-brace as the string's close, then exit
    the object early at the next ``}``."""
    _stub_agent(monkeypatch)
    _stub_read_rows(monkeypatch, [{"coin_id": "bitcoin"}])
    _stub_complete(
        monkeypatch,
        '{"entity_type": "obs", '
        '"display_name": "Has \\"escaped\\" quotes before }", '
        '"identity_columns": ["coin_id"], "name_column": null, '
        '"property_mappings": []}',
    )

    config, reason = asyncio.run(
        llm_proposer.propose_mapping_via_llm(
            session=None,  # type: ignore[arg-type]
            datatable=_datatable(),
            profile=_profile(_COINGECKO_COLUMNS),
            existing_entity_types=[],
        )
    )
    assert config is not None, reason
    assert "escaped" in config["display_name"]


def test_picks_first_of_multiple_top_level_objects(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When the response contains two top-level JSON objects, the
    scan returns the first -- the second isn't merged into the first
    and isn't preferred over it."""
    _stub_agent(monkeypatch)
    _stub_read_rows(monkeypatch, [{"coin_id": "bitcoin"}])
    _stub_complete(
        monkeypatch,
        '{"entity_type": "first", "display_name": "First", '
        '"identity_columns": ["coin_id"], "name_column": null, '
        '"property_mappings": []}\n\n'
        "Or alternatively:\n\n"
        '{"entity_type": "second", "display_name": "Second", '
        '"identity_columns": ["coin_id"], "name_column": null, '
        '"property_mappings": []}',
    )

    config, reason = asyncio.run(
        llm_proposer.propose_mapping_via_llm(
            session=None,  # type: ignore[arg-type]
            datatable=_datatable(),
            profile=_profile(_COINGECKO_COLUMNS),
            existing_entity_types=[],
        )
    )
    # Raw json.loads will fail (two objects in one stream), then the
    # fence regex misses (no fence), then the brace scan returns the
    # FIRST object.
    assert config is not None, reason
    assert config["entity_type"] == "first"


def test_property_names_are_not_singularized(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Property names must be slugged WITHOUT the entity-type
    singularizer. ``status``/``notes``/``details`` end in a lone ``s``;
    running them through ``_slug`` (which strips a trailing ``s`` to turn
    a plural table name into a singular entity type) silently corrupts
    them to ``statu``/``note``/``detail``. Property columns are singular
    attributes, so their names must survive verbatim."""
    columns = [
        {"name": "recon_id", "property_type": "string"},
        {"name": "status", "property_type": "string"},
        {"name": "notes", "property_type": "string"},
        {"name": "details", "property_type": "string"},
    ]
    _stub_agent(monkeypatch)
    _stub_read_rows(monkeypatch, [{"recon_id": "R-1"}])
    _stub_complete(
        monkeypatch,
        '{"entity_type": "reconciliations", "display_name": "Reconciliation", '
        '"identity_columns": ["recon_id"], "name_column": null, '
        '"property_mappings": ['
        '{"column": "status", "property": "status", "type": "string"}, '
        '{"column": "notes", "property": "notes", "type": "string"}, '
        '{"column": "details", "property": "details", "type": "string"}]}',
    )

    config, reason = asyncio.run(
        llm_proposer.propose_mapping_via_llm(
            session=None,  # type: ignore[arg-type]
            datatable=_datatable(),
            profile=_profile(columns),
            existing_entity_types=[],
        )
    )
    assert config is not None, reason
    assert reason is None
    # Entity type IS singularized (plural table -> singular type).
    assert config["entity_type"] == "reconciliation"
    props = {p["property"] for p in config["property_mappings"]}
    assert props == {"status", "notes", "details"}, props
