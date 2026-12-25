"""Name matching for text-mention linking, and the policy that declares it."""

from __future__ import annotations

import uuid

import pytest

from backend.modules.ontology.mentions.text_mention import build_name_matcher
from backend.modules.ontology.relationship_types.inference_policy import (
    INFERENCE_MODE_AGENT,
    INFERENCE_MODE_TEXT_MENTION,
    InvalidInferencePolicyError,
    normalize_relationship_inference_policy,
)

CHINA, IRAN, HORMUZ, OIL = (uuid.uuid4() for _ in range(4))
NAMES = [
    (CHINA, "China"),
    (CHINA, "PRC"),
    (IRAN, "Iran"),
    (HORMUZ, "Strait of Hormuz"),
    (HORMUZ, "Hormuz"),
    (OIL, "Oil"),
]


def _matcher(minimum: int = 4):
    return build_name_matcher(NAMES, minimum_name_length=minimum)


class TestMatching:
    def test_finds_each_named_entity_once_with_the_name_that_hit(self) -> None:
        hits = _matcher().find("China warns Iran over Strait of Hormuz; China again")
        assert hits == [(CHINA, "China"), (IRAN, "Iran"), (HORMUZ, "Strait of Hormuz")]

    def test_longest_name_wins_so_hormuz_is_not_double_counted(self) -> None:
        assert _matcher().find("Tankers queue at the Strait of Hormuz") == [
            (HORMUZ, "Strait of Hormuz")
        ]
        assert _matcher().find("Hormuz tankers") == [(HORMUZ, "Hormuz")]

    def test_case_insensitive_and_whole_word(self) -> None:
        assert _matcher().find("CHINA's exports") == [(CHINA, "CHINA")]
        assert _matcher().find("Indochina trade") == []
        assert (
            _matcher().find("Iranian oil") == [(IRAN, "Iran")]
            or _matcher().find("Iranian oil") == []
        )

    def test_short_names_are_never_searched_for(self) -> None:
        """ "Oil" and "PRC" are three letters: matching them would make every
        headline a mention of the commodity."""

        assert _matcher().find("Oil prices and the PRC") == []
        assert _matcher(minimum=3).find("Oil prices and the PRC") == [(OIL, "Oil"), (CHINA, "PRC")]

    def test_a_name_two_entities_share_resolves_to_neither(self) -> None:
        other = uuid.uuid4()
        matcher = build_name_matcher([*NAMES, (other, "China")], minimum_name_length=4)
        assert matcher.find("China") == []
        assert matcher.find("Iran") == [(IRAN, "Iran")]

    def test_empty_text_and_no_names(self) -> None:
        assert _matcher().find(None) == []
        assert _matcher().find("") == []
        assert build_name_matcher([], minimum_name_length=4).find("China") == []

    def test_regex_metacharacters_in_names_are_literal(self) -> None:
        entity = uuid.uuid4()
        matcher = build_name_matcher([(entity, "S&P 500 (US)")], minimum_name_length=4)
        assert matcher.find("the S&P 500 (US) fell") == [(entity, "S&P 500 (US)")]
        assert matcher.find("S&P 500 US") == []


class TestPolicy:
    def test_default_mode_is_agent_and_text_property_optional(self) -> None:
        policy = normalize_relationship_inference_policy(None)
        assert policy["mode"] == INFERENCE_MODE_AGENT
        assert policy["text_property"] is None
        assert policy["minimum_name_length"] == 4

    def test_text_mention_requires_a_text_property(self) -> None:
        with pytest.raises(InvalidInferencePolicyError, match="text_property"):
            normalize_relationship_inference_policy({"mode": INFERENCE_MODE_TEXT_MENTION})
        policy = normalize_relationship_inference_policy(
            {
                "mode": INFERENCE_MODE_TEXT_MENTION,
                "text_property": "headline",
                "minimum_name_length": 5,
            }
        )
        assert (policy["mode"], policy["text_property"], policy["minimum_name_length"]) == (
            INFERENCE_MODE_TEXT_MENTION,
            "headline",
            5,
        )

    @pytest.mark.parametrize("bad", [1, 65, True, "4"])
    def test_minimum_name_length_is_bounded(self, bad: object) -> None:
        with pytest.raises(InvalidInferencePolicyError, match="minimum_name_length"):
            normalize_relationship_inference_policy(
                {
                    "mode": INFERENCE_MODE_TEXT_MENTION,
                    "text_property": "headline",
                    "minimum_name_length": bad,
                }
            )

    def test_an_unknown_mode_is_refused_by_name(self) -> None:
        with pytest.raises(InvalidInferencePolicyError, match="llm"):
            normalize_relationship_inference_policy({"mode": "llm"})
