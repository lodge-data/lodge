"""Work fanned out to thread pools keeps the tenant it was started for.

Funding, metering and the customer-only refusal read the ambient tenant. A
pool thread that lost it would run AI work as unscoped platform work.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from backend.core.middleware.tenant_context import get_tenant_id, tenant_scope
from backend.modules.managed_pipelines import enrichment_runtime


def test_pipeline_web_search_threads_run_in_the_starting_tenant(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[uuid.UUID | None] = []

    class _Searcher:
        def search(self, query: str, *, num_results: int) -> list:
            seen.append(get_tenant_id())
            return []

    monkeypatch.setattr(enrichment_runtime, "_build_web_searcher", lambda _provider: _Searcher())
    monkeypatch.setattr(enrichment_runtime, "is_run_cancel_requested", lambda _run_id: False)
    tenant_id = uuid.uuid4()

    with tenant_scope(tenant_id):
        enrichment_runtime._search_distinct_queries(
            provider="exa",
            queries=["a", "b", "c", "d"],
            results_per_row=1,
            concurrency=4,
            run_node=SimpleNamespace(run_id=uuid.uuid4(), node_key="enrich"),
        )

    assert seen == [tenant_id] * 4
