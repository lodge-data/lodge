from __future__ import annotations

from typing import Any

import httpx
import pytest

from backend.modules.ontology.identity_resolution.candidates import scoring_backends
from backend.modules.ontology.identity_resolution.outcomes import SAME_ENTITY, PairResolution


class _OutcomeResponse:
    status_code = 200
    text = ""

    def __init__(self, results: list[dict[str, Any]]) -> None:
        self._results = results

    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict[str, Any]:
        return {"results": self._results}


class _SlowBatchClient:
    attempted_sizes: list[int] = []

    def __init__(self, **_kwargs: Any) -> None:
        pass

    def __enter__(self) -> _SlowBatchClient:
        return self

    def __exit__(self, *_exc: object) -> None:
        return None

    def post(self, url: str, json: dict[str, Any], headers: dict[str, str]) -> _OutcomeResponse:
        del headers
        pairs = json["pairs"]
        type(self).attempted_sizes.append(len(pairs))
        if len(pairs) > 1:
            raise httpx.ReadTimeout(
                "slow batch",
                request=httpx.Request("POST", url),
            )
        marker = int(pairs[0][0][1:])
        return _OutcomeResponse([{"outcome": SAME_ENTITY, "confidence": marker / 10}])


def test_score_pairs_remote_bisects_read_timeout_batches(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _SlowBatchClient.attempted_sizes = []
    monkeypatch.setattr(httpx, "Client", _SlowBatchClient)
    monkeypatch.setattr(
        scoring_backends.time,
        "sleep",
        lambda _seconds: pytest.fail("splittable timeouts must not sleep and retry"),
    )

    scores = scoring_backends._score_pairs_remote(
        "http://gpu:8001",
        ["k1", "k2", "k3"],
        [["L1", "R1"], ["L2", "R2"], ["L3", "R3"]],
        batch_size=3,
    )

    assert scores == {
        "k1": PairResolution(SAME_ENTITY, 0.1),
        "k2": PairResolution(SAME_ENTITY, 0.2),
        "k3": PairResolution(SAME_ENTITY, 0.3),
    }
    assert _SlowBatchClient.attempted_sizes == [3, 1, 2, 1, 1]
