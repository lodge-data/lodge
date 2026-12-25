"""The binary Fellegi-Sunter lane never rejects a pair that differs by a typo.

Token-set Jaccard scores "Theo Varniger"/"Theo Varninger" 1/3, so the name
landed on DISAGREE exactly like two unrelated names, and ``distinct_on_mismatch``
turned that into distinct at confidence 1.0. The typo pairs below are the
kind that were rejected that way; FS must defer them to the adjudicator while
still rejecting pairs whose names genuinely differ.
"""

from __future__ import annotations

import pytest
from lodge_linkage import linker
from lodge_linkage.comparisons import (
    bounded_edit_distance,
    is_spelling_variant,
)

from backend.modules.ontology.identity_resolution.candidates.probabilistic_fs import (
    BinaryFSConfig,
    run_binary_fs_pair_scores,
)
from backend.modules.ontology.identity_resolution.outcomes import DISTINCT

pytestmark = pytest.mark.unit


class _Entity:
    def __init__(self, entity_id: str, name: str, **properties: str) -> None:
        self.id = entity_id
        self.canonical_name = name
        self.properties = properties


def _snapshot(entity: _Entity) -> dict:
    return {"canonical_name": entity.canonical_name, "properties": entity.properties}


def _config(*comparisons: dict) -> BinaryFSConfig:
    return BinaryFSConfig.from_contract_metadata(
        {
            "binary_fs_scorer": {
                "enabled": True,
                "acknowledged_binary_entity_type": True,
                "comparisons": list(comparisons),
            }
        }
    )


_ROSTER_NAME = {
    "field": "canonical_name",
    "required": True,
    "distinct_on_mismatch": True,
    "split_on_punctuation": True,
}


def _verdict(
    monkeypatch: pytest.MonkeyPatch,
    config: BinaryFSConfig,
    left: _Entity,
    right: _Entity,
    *,
    probability: float,
):
    monkeypatch.setattr(linker, "match_probability", lambda _vector, _model: probability)
    result = run_binary_fs_pair_scores(
        entities=[left, right], pair_keys={"a:b"}, config=config, entity_snapshot=_snapshot
    )
    return result.outcomes.get("a:b")


@pytest.mark.parametrize(
    ("left_name", "right_name", "team"),
    [
        ("Theo Varniger", "Theo Varninger", "Northfield"),
        ("Da'Melra Croft", "Damelra Croft", "Eastbrook Hall"),
        ("Nole Vansen", "Nole Vanson", "Stonehill Cross"),
        ("Marisela Durevinius", "Marisela Derevinius", "Lakeshore State"),
        ("Remi Tolvan", "Remi Tolvam", "Westvale"),
        ("Lida Orns", "Lida Orna", "Westvale"),
        ("Wylie Semp", "Wylie Stemp", "Westvale"),
        ("Elly Dorvey", "Ella Dorvey", "Westvale"),
        # Possibly two people, but FS cannot tell; the adjudicator decides.
        ("Morven Calder III", "Morven Calder II", "Westvale"),
    ],
)
def test_a_same_team_typo_variant_is_deferred_not_rejected(
    monkeypatch: pytest.MonkeyPatch, left_name: str, right_name: str, team: str
) -> None:
    config = _config(_ROSTER_NAME, {"field": "team"})
    left = _Entity("a", left_name, team=team)
    right = _Entity("b", right_name, team=team)

    assert _verdict(monkeypatch, config, left, right, probability=0.5) is None


@pytest.mark.parametrize(
    ("left_name", "right_name"),
    [("Marin Delacor", "Maki Delacor"), ("Daron Quill", "Zemarri Boldwin")],
)
def test_clearly_different_names_on_one_team_are_still_rejected(
    monkeypatch: pytest.MonkeyPatch, left_name: str, right_name: str
) -> None:
    config = _config(_ROSTER_NAME, {"field": "team"})
    left = _Entity("a", left_name, team="Westvale")
    right = _Entity("b", right_name, team="Westvale")

    verdict = _verdict(monkeypatch, config, left, right, probability=0.5)

    assert verdict is not None
    assert verdict.outcome == DISTINCT


def test_the_weight_path_also_defers_a_typo_variant(monkeypatch: pytest.MonkeyPatch) -> None:
    # No distinct_on_mismatch: the fitted weights alone put the pair below the
    # non-match threshold, and the typo still defers.
    config = _config({"field": "canonical_name"}, {"field": "team"})
    left = _Entity("a", "Theo Varniger", team="Northfield")
    right = _Entity("b", "Theo Varninger", team="Northfield")

    assert _verdict(monkeypatch, config, left, right, probability=0.001) is None


def test_a_one_character_identifier_difference_is_still_distinct(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = _config({"field": "canonical_name"}, {"field": "player_id", "close_threshold": None})
    left = _Entity("a", "Jane Doe", player_id="ABC-123456")
    right = _Entity("b", "Jane Doe", player_id="ABC-123457")

    verdict = _verdict(monkeypatch, config, left, right, probability=0.001)

    assert verdict is not None
    assert verdict.outcome == DISTINCT


@pytest.mark.parametrize(
    ("left", "right", "limit", "expected"),
    [
        ("john", "jhon", 1, 1),
        ("varniger", "varninger", 1, 1),
        ("marin", "maki", 1, None),
        ("marin", "maki", 2, 2),
        ("", "ab", 2, 2),
        ("abc", "abc", 0, 0),
    ],
)
def test_bounded_edit_distance(left: str, right: str, limit: int, expected: int | None) -> None:
    assert bounded_edit_distance(left, right, limit) == expected


def test_short_values_are_never_spelling_variants() -> None:
    assert not is_spelling_variant("2025", "2026")
    assert is_spelling_variant("nole vansen", "nole vanson")
