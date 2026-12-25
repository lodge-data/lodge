"""Remote ANN retrieval never decodes a hostile embedding service's whole body.

``embedding_base_url`` comes from a resolution contract, so the service's
answers are bounded: the index description by a small cap, the search result
by the largest result the request could legitimately produce.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import httpx
import pytest
import respx

from backend.core.ann_wire import result_payload
from backend.modules.ontology.identity_resolution.candidates import remote_ann
from backend.tests.support.decompression_bomb import (
    PEAK_BUDGET_BYTES,
    bomb_response,
    traced_peak,
)

pytestmark = pytest.mark.unit

_BASE = "https://ann.example"
_TOP_K = 2


def _metadata(count: int) -> list[remote_ann._EmbeddingMetadata]:
    return [
        remote_ann._EmbeddingMetadata(
            entity_id=uuid.uuid4(),
            canonical_entity_id=uuid.uuid4(),
            rendered_hash=f"{index:064x}",
            is_active=True,
            is_source=True,
        )
        for index in range(count)
    ]


@pytest.fixture
def metadata(monkeypatch: pytest.MonkeyPatch) -> list[remote_ann._EmbeddingMetadata]:
    rows = _metadata(3)
    monkeypatch.setattr(remote_ann, "_load_embedding_metadata", lambda *_a, **_k: rows)
    monkeypatch.setattr(remote_ann, "current_project_branch_id", lambda: None)
    return rows


def _neighbors() -> remote_ann.RemoteAnnNeighbors:
    return remote_ann.remote_embedding_neighbors(
        None,  # type: ignore[arg-type] - metadata loading is replaced
        tenant_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        model_version="encoder-test",
        scope=SimpleNamespace(comparable=("person",), all_world=False, excluded_non_world=()),
        active_revision_id=None,
        base_url=_BASE,
        api_key_env="",
        safety_cap=_TOP_K,
        max_distance=1.0,
        batch_size=64,
        shard_count=1,
        shard_index=0,
        source_frontier_entity_ids=None,
    )


def _cache_hit(rows: list[remote_ann._EmbeddingMetadata]) -> httpx.Response:
    return httpx.Response(
        200, json={"digest": remote_ann._metadata_digest(rows), "count": len(rows)}
    )


def test_search_result_bomb_is_refused_within_bounded_memory(
    mock_httpx: respx.MockRouter, metadata: list[remote_ann._EmbeddingMetadata]
) -> None:
    mock_httpx.get(url__startswith=f"{_BASE}/vector-indexes/").mock(
        return_value=_cache_hit(metadata)
    )
    mock_httpx.post(url__startswith=f"{_BASE}/vector-indexes/").mock(
        side_effect=lambda request: bomb_response(request, asynchronous=False)
    )

    outcome, peak = traced_peak(_neighbors)

    assert peak < PEAK_BUDGET_BYTES, peak
    assert isinstance(outcome, httpx.HTTPError)
    limit = remote_ann._search_result_max_bytes(source_count=3, top_k=_TOP_K)
    assert f"larger than the {limit}-byte limit" in str(outcome)


def test_index_description_bomb_is_refused_within_bounded_memory(
    mock_httpx: respx.MockRouter, metadata: list[remote_ann._EmbeddingMetadata]
) -> None:
    mock_httpx.get(url__startswith=f"{_BASE}/vector-indexes/").mock(
        side_effect=lambda request: bomb_response(
            request, asynchronous=False, headers={"content-type": "application/json"}
        )
    )

    outcome, peak = traced_peak(_neighbors)

    assert peak < PEAK_BUDGET_BYTES, peak
    assert isinstance(outcome, httpx.HTTPError)
    assert f"larger than the {remote_ann._INDEX_CONTROL_MAX_BYTES}-byte limit" in str(outcome)


def test_largest_legitimate_search_result_is_read_whole(
    mock_httpx: respx.MockRouter, metadata: list[remote_ann._EmbeddingMetadata]
) -> None:
    # Every source saturated with top_k neighbors: the largest valid answer.
    pairs = [
        (source, (source + offset) % len(metadata), 0.25)
        for source in range(len(metadata))
        for offset in range(1, _TOP_K + 1)
    ]
    payload = result_payload(pairs, set(range(len(metadata))))
    assert len(payload) == remote_ann._search_result_max_bytes(
        source_count=len(metadata), top_k=_TOP_K
    )
    mock_httpx.get(url__startswith=f"{_BASE}/vector-indexes/").mock(
        return_value=_cache_hit(metadata)
    )
    mock_httpx.post(url__startswith=f"{_BASE}/vector-indexes/").mock(
        return_value=httpx.Response(200, content=payload)
    )

    result = _neighbors()

    assert len(list(result.rows)) == len(pairs)
    assert result.saturated_entity_ids == {row.entity_id for row in metadata}
    assert result.cache_hit is True
