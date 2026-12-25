"""Errors that named the wrong cause, or named no fix at all.

Each of these cost real debugging time by describing a problem the reader did
not have: a security refusal for a column that merely starts with a digit, a
malformed-run-id warning when the run id was fine, and a schema violation that
withheld which field violated it.
"""

from __future__ import annotations

import uuid

import jsonschema
import pytest

from backend.core.connectors.sources.firecrawl.config import FirecrawlConfigError
from backend.core.connectors.sources.firecrawl.structured_extraction import (
    parse_extraction_contract,
    validated_extraction_rows,
)
from backend.core.security.sql_safety import (
    PG_IDENT_RE,
    identifier_rejection,
    suggest_identifier,
)

pytestmark = pytest.mark.unit


class TestIdentifierRejection:
    def test_leading_digit_is_not_reported_as_a_safety_problem(self) -> None:
        """`155mm_text_match` is a perfectly safe string. Calling it "unsafe"
        sent the reader looking for an injection vector that did not exist."""
        message = identifier_rejection("155mm_text_match")

        assert "cannot start with a digit" in message
        assert "unsafe" not in message.lower()
        assert "col_155mm_text_match" in message

    def test_capitalisation_is_reported_as_capitalisation(self) -> None:
        message = identifier_rejection("Award Description")

        assert "letters, digits, and underscores" in message
        assert "award_description" in message

    def test_names_the_length_rule_with_the_actual_length(self) -> None:
        message = identifier_rejection("a" * 70)

        assert "limited to 63 characters" in message
        assert "is 70" in message

    def test_every_suggestion_is_actually_valid(self) -> None:
        """A suggestion that does not pass the rule is worse than none: the
        reader pastes it and hits the same error."""
        for name in (
            "155mm_text_match",
            "Award Description",
            "a" * 70,
            "  spaced  out  ",
            "%%%",
            "2021",
            'evil"; DROP TABLE x--',
        ):
            assert PG_IDENT_RE.fullmatch(suggest_identifier(name)), name

    def test_kind_is_used_in_the_message(self) -> None:
        assert "as a table name" in identifier_rejection("9lives", kind="table")


class TestFirecrawlSchemaViolation:
    def _contract(self):
        # Built through the real parser so the test cannot drift from the
        # contract shape the tool actually produces.
        return parse_extraction_contract(
            {
                "type": "object",
                "properties": {
                    "records": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "title": {"type": "string"},
                                "contract_value": {"type": "string"},
                            },
                            "required": ["title", "contract_value"],
                        },
                    }
                },
                "required": ["records"],
            },
            records_field="records",
        )

    def test_names_the_offending_field_and_the_repair(self) -> None:
        """The raw jsonschema message is "None is not of type 'string'" with no
        indication of which field, on which record, or what to do."""
        with pytest.raises(FirecrawlConfigError) as caught:
            validated_extraction_rows(
                self._contract(),
                {"records": [{"title": "Award", "contract_value": None}]},
                url="https://example.com/a",
                fetched_at="2026-08-02T00:00:00Z",
            )

        message = str(caught.value)
        assert "contract_value" in message
        assert '["string", "null"]' in message
        assert "discard every record on the page" in message

    def test_no_null_hint_when_the_failure_is_not_a_null(self) -> None:
        """Guessing at a repair for an unrelated failure would be worse than
        the plain message."""
        with pytest.raises(FirecrawlConfigError) as caught:
            validated_extraction_rows(
                self._contract(),
                {"records": [{"title": "Award", "contract_value": 12}]},
                url="https://example.com/a",
                fetched_at="2026-08-02T00:00:00Z",
            )

        message = str(caught.value)
        assert "contract_value" in message
        assert "did not state a value" not in message

    def test_hint_extends_an_existing_type_list(self) -> None:
        contract = parse_extraction_contract(
            {
                "type": "object",
                "properties": {
                    "records": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {"amount": {"type": ["string", "number"]}},
                            "required": ["amount"],
                        },
                    }
                },
                "required": ["records"],
            },
            records_field="records",
        )

        with pytest.raises(FirecrawlConfigError) as caught:
            validated_extraction_rows(
                contract,
                {"records": [{"amount": None}]},
                url="https://example.com/a",
                fetched_at="2026-08-02T00:00:00Z",
            )

        assert '["string", "number", "null"]' in str(caught.value)


class TestPipelineAdvanceRejection:
    def test_branch_route_failure_does_not_blame_the_run_id(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """The run id was valid; the branch route was rejected. The old message
        named only the run id, which is where the time went."""
        from backend.workers.managed_pipelines import advance_managed_pipeline_run

        run_id = str(uuid.uuid4())
        with caplog.at_level("WARNING"):
            # No branch scope is active, so a message naming one disagrees with
            # the broker-stamped context and fails closed.
            advance_managed_pipeline_run.fn(run_id, None, str(uuid.uuid4()))

        text = caplog.text
        assert "project_branch_id" in text
        assert "is not a UUID" not in text
        assert "from inside that branch's scope" in text

    def test_malformed_run_id_says_so(self, caplog: pytest.LogCaptureFixture) -> None:
        from backend.workers.managed_pipelines import advance_managed_pipeline_run

        with caplog.at_level("WARNING"):
            advance_managed_pipeline_run.fn("not-a-uuid")

        assert "run_id='not-a-uuid' is not a UUID" in caplog.text

    def test_malformed_actor_id_names_the_actor(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        from backend.workers.managed_pipelines import advance_managed_pipeline_run

        run_id = str(uuid.uuid4())
        with caplog.at_level("WARNING"):
            advance_managed_pipeline_run.fn(run_id, "nope")

        assert "actor_id='nope' is not a UUID" in caplog.text
        assert run_id in caplog.text


def test_jsonschema_json_path_is_available() -> None:
    """The repair hint depends on ``json_path``; pin the dependency's API so an
    upgrade that renames it fails here rather than silently degrading every
    extraction error back to an unlocated message."""
    error = jsonschema.ValidationError("boom", path=["records", 0, "title"])
    assert error.json_path == "$.records[0].title"
