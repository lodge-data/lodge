"""Tests for notification verb-pattern matching."""

from __future__ import annotations

import pytest

from backend.modules.notifications import verb_matches_patterns

pytestmark = pytest.mark.unit


class TestVerbMatching:
    def test_empty_matches_all(self) -> None:
        assert verb_matches_patterns("asset.tag.added", {}) is True

    def test_include_exact(self) -> None:
        patterns = {"include": ["asset.tag.added"]}
        assert verb_matches_patterns("asset.tag.added", patterns) is True
        assert verb_matches_patterns("asset.tag.removed", patterns) is False

    def test_include_glob(self) -> None:
        patterns = {"include": ["asset.tag.*"]}
        assert verb_matches_patterns("asset.tag.added", patterns) is True
        assert verb_matches_patterns("asset.tag.removed", patterns) is True
        assert verb_matches_patterns("asset.archive", patterns) is False

    def test_exclude_wins_over_include(self) -> None:
        patterns = {
            "include": ["asset.*"],
            "exclude": ["asset.tag.removed"],
        }
        assert verb_matches_patterns("asset.tag.added", patterns) is True
        assert verb_matches_patterns("asset.tag.removed", patterns) is False

    def test_exclude_only(self) -> None:
        # No include means everything passes the include test; exclude
        # then drops specific verbs.
        patterns = {"exclude": ["project.member.*"]}
        assert verb_matches_patterns("asset.tag.added", patterns) is True
        assert verb_matches_patterns("project.member.added", patterns) is False


class TestLegacyOntologyPatterns:
    def test_mute_does_not_expand_legacy_ontology_interest(self):
        patterns = {
            "include": ["ontology.*"],
            "exclude": ["ontology.contract_incomplete"],
        }
        assert not verb_matches_patterns("ontology.contract_incomplete", patterns)
        assert not verb_matches_patterns("ontology.tabular.materialized", patterns)
        assert verb_matches_patterns("ontology.resolution_needs_review", patterns)
        assert patterns["include"] == ["ontology.*"]
