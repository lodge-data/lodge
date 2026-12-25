"""The binary Fellegi-Sunter lane never rejects a pair whose name is abbreviated.

Cross-project school linking compared "Illinois State Univ." with "Illinois
State University" and "Wofford" with "Wofford College". Token-set Jaccard put
each name on DISAGREE, the other fields were blank on one side, and the pair
was ruled distinct at p(match)=0.0000, so it never reached the adjudicator. FS
must defer those pairs while still rejecting schools whose names share words
but name a different place.
"""

from __future__ import annotations

import pytest
from lodge_linkage import linker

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


def _school_config(*, distinct_on_mismatch: bool) -> BinaryFSConfig:
    return BinaryFSConfig.from_contract_metadata(
        {
            "binary_fs_scorer": {
                "enabled": True,
                "acknowledged_binary_entity_type": True,
                "comparisons": [
                    {
                        "field": "canonical_name",
                        "required": True,
                        "close_threshold": 0.9,
                        "split_on_punctuation": True,
                        "distinct_on_mismatch": distinct_on_mismatch,
                    },
                    {"field": "state_region"},
                    {"field": "conference"},
                ],
            }
        }
    )


def _verdict(
    monkeypatch: pytest.MonkeyPatch,
    left_name: str,
    right_name: str,
    *,
    distinct_on_mismatch: bool,
):
    # p(match)=0.0 is what production computed for these pairs.
    monkeypatch.setattr(linker, "match_probability", lambda _vector, _model: 0.0)
    left = _Entity("a", left_name, state_region="IL", conference="MVC")
    right = _Entity("b", right_name)
    result = run_binary_fs_pair_scores(
        entities=[left, right],
        pair_keys={"a:b"},
        config=_school_config(distinct_on_mismatch=distinct_on_mismatch),
        entity_snapshot=_snapshot,
    )
    return result.outcomes.get("a:b")


ABBREVIATED_SCHOOLS = [
    ("Illinois State Univ.", "Illinois State University"),
    ("Wofford", "Wofford College"),
    ("Florida State", "Florida State University"),
    ("Western Carolina", "Western Carolina University"),
    ("Southern Utah Univ.", "Southern Utah University"),
    # Possibly a branch campus; FS cannot tell, so the adjudicator decides.
    ("Penn State", "Penn State Abington"),
]

DIFFERENT_SCHOOLS = [
    ("Ball State University", "Long Beach State University"),
    ("Illinois State University", "Idaho State University"),
    ("University of Georgia", "Georgia Southern University"),
    ("Seton Hall University", "Marshall University"),
]


@pytest.mark.parametrize("distinct_on_mismatch", [False, True])
@pytest.mark.parametrize(("left_name", "right_name"), ABBREVIATED_SCHOOLS)
def test_an_abbreviated_school_name_is_deferred_not_rejected(
    monkeypatch: pytest.MonkeyPatch,
    left_name: str,
    right_name: str,
    distinct_on_mismatch: bool,
) -> None:
    verdict = _verdict(
        monkeypatch, left_name, right_name, distinct_on_mismatch=distinct_on_mismatch
    )

    assert verdict is None


@pytest.mark.parametrize("distinct_on_mismatch", [False, True])
@pytest.mark.parametrize(("left_name", "right_name"), DIFFERENT_SCHOOLS)
def test_a_different_school_sharing_words_is_still_rejected(
    monkeypatch: pytest.MonkeyPatch,
    left_name: str,
    right_name: str,
    distinct_on_mismatch: bool,
) -> None:
    verdict = _verdict(
        monkeypatch, left_name, right_name, distinct_on_mismatch=distinct_on_mismatch
    )

    assert verdict is not None
    assert verdict.outcome == DISTINCT
