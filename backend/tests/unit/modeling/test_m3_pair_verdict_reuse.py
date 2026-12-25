"""M3 scores a pair once per content: later runs reuse the stored verdict.

``_score_pairs_remote`` asks the run's verdict store for every pair before it
calls the model and records each returned batch as it lands, so a re-run after
a source refresh, a retry, or a resumed run pays only for new and changed pairs.
"""

from __future__ import annotations

from types import SimpleNamespace

import httpx
import pytest

from backend.modules.ontology.identity_resolution.candidates import adjudication, scoring_backends
from backend.modules.ontology.identity_resolution.outcomes import SAME_ENTITY, PairResolution
from backend.modules.ontology.identity_resolution.pair_verdicts import pair_content_digest

pytestmark = pytest.mark.unit

URL = "http://gpu:8001"
MODEL = '{"model":"m3-v148","render_version":6}'


class _Verdicts:
    """The store's contract: load by content digest, save (digest, verdict) rows."""

    def __init__(self) -> None:
        self.rows: dict[str, PairResolution] = {}

    def load(self, digests):
        return {digest: self.rows[digest] for digest in digests if digest in self.rows}

    def save(self, verdicts) -> None:
        for digest, verdict in verdicts:
            self.rows.setdefault(digest, verdict)


class _Store:
    def __init__(self, verdicts: _Verdicts) -> None:
        self.pair_verdicts = verdicts


class _Client:
    """Scores ``L<n>`` as same_entity at confidence n/10 and records what it was sent."""

    posted: list[list[list[str]]] = []

    def __init__(self, **_kwargs) -> None:
        pass

    def __enter__(self) -> _Client:
        return self

    def __exit__(self, *_exc) -> None:
        pass

    def post(self, _url, json, headers):
        type(self).posted.append(json["pairs"])
        results = [
            {"outcome": SAME_ENTITY, "confidence": float(pair[0][1:]) / 10}
            for pair in json["pairs"]
        ]
        return httpx.Response(200, json={"results": results}, request=httpx.Request("POST", _url))


class _NoClient:
    def __init__(self, **_kwargs) -> None:
        raise AssertionError("every pair was stored: the model must not be called")


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> type[_Client]:
    _Client.posted = []
    monkeypatch.setattr(httpx, "Client", _Client)
    return _Client


def _score(keys, pairs, verdicts: _Verdicts, *, model: str = MODEL):
    return scoring_backends._score_pairs_remote(
        URL, keys, pairs, batch_size=2, model_identity=model, checkpoint_store=_Store(verdicts)
    )


KEYS = ["a:b", "c:d", "e:f"]
PAIRS = [["L1", "R1"], ["L2", "R2"], ["L3", "R3"]]


def test_a_second_run_over_unchanged_pairs_never_calls_the_model(
    client, monkeypatch: pytest.MonkeyPatch
) -> None:
    verdicts = _Verdicts()
    first = _score(KEYS, PAIRS, verdicts)
    assert len(client.posted) == 2
    assert len(verdicts.rows) == len(KEYS)

    monkeypatch.setattr(httpx, "Client", _NoClient)
    again = _score(KEYS, PAIRS, verdicts)

    assert again == first


def test_only_new_and_changed_pairs_are_sent(client) -> None:
    verdicts = _Verdicts()
    _score(KEYS, PAIRS, verdicts)
    client.posted = []

    # "c:d" changed text, "g:h" is new, the rest are unchanged.
    keys = ["a:b", "c:d", "e:f", "g:h"]
    pairs = [["L1", "R1"], ["L5", "R2 edited"], ["L3", "R3"], ["L4", "R4"]]
    scores = _score(keys, pairs, verdicts)

    sent = sorted(tuple(sent_pair) for batch in client.posted for sent_pair in batch)
    assert sent == [("L4", "R4"), ("L5", "R2 edited")]
    assert scores["c:d"].confidence == pytest.approx(0.5)
    assert scores["a:b"].confidence == pytest.approx(0.1)


def test_a_new_model_rescores_everything(client) -> None:
    verdicts = _Verdicts()
    _score(KEYS, PAIRS, verdicts)
    client.posted = []

    _score(KEYS, PAIRS, verdicts, model='{"model":"m3-v149","render_version":6}')

    assert sum(len(batch) for batch in client.posted) == len(KEYS)


def test_without_a_store_every_pair_is_scored(client) -> None:
    scoring_backends._score_pairs_remote(URL, KEYS, PAIRS, batch_size=2)
    scoring_backends._score_pairs_remote(URL, KEYS, PAIRS, batch_size=2)

    assert sum(len(batch) for batch in client.posted) == 2 * len(KEYS)


def test_the_digest_covers_model_record_ids_and_text() -> None:
    base = pair_content_digest(model_identity=MODEL, key="a:b", pair=["x", "y", "none_obvious"])

    assert base == pair_content_digest(
        model_identity=MODEL, key="a:b", pair=["x", "y", "none_obvious"]
    )
    assert base != pair_content_digest(
        model_identity="other", key="a:b", pair=["x", "y", "none_obvious"]
    )
    assert base != pair_content_digest(
        model_identity=MODEL, key="a:c", pair=["x", "y", "none_obvious"]
    )
    assert base != pair_content_digest(model_identity=MODEL, key="a:b", pair=["x", "y", "alias"])


def test_scorer_identity_ignores_settings_applied_after_scoring() -> None:
    """A recalibration or a new confidence floor changes what a verdict does, not
    what M3 answered, so stored verdicts survive it; a new model version does not."""

    def contract(**metadata):
        return SimpleNamespace(metadata_json={"learned_scorer_model_version_id": "v1", **metadata})

    served = {"model_id": "m3-v148", "render_version": 6, "outcome_auto_thresholds": {"same": 0.9}}
    base = adjudication.scorer_identity(contract(), served_metadata=served, configured_model=True)

    recalibrated = adjudication.scorer_identity(
        contract(
            learned_scorer_cannot_link_min_confidence=0.95,
            learned_scorer_threshold_policy="contract",
            binary_fs_scorer={"enabled": True},
        ),
        served_metadata={**served, "outcome_auto_thresholds": {"same": 0.5}},
        configured_model=True,
    )
    new_version = adjudication.scorer_identity(
        contract(learned_scorer_model_version_id="v2"),
        served_metadata=served,
        configured_model=True,
    )
    new_checkpoint = adjudication.scorer_identity(
        contract(), served_metadata={**served, "model_id": "m3-v149"}, configured_model=True
    )

    assert recalibrated == base
    assert new_version != base
    assert new_checkpoint != base
