from datetime import datetime, timezone
from typing import Any

import pytest

import backend.modules.managed_pipelines.enrichment_runtime as enrichment_runtime
from backend.models.pipelines.enums import ManagedPipelineNodeType
from backend.models.pipelines.runs import ManagedPipelineRunNode
from backend.modules.managed_pipelines.enrichment_providers import WebSearchResult
from backend.modules.managed_pipelines.graph.execution import ExecutionNode


class _RecordingSession:
    def __init__(self) -> None:
        self.flush_count = 0
        self.commit_count = 0

    def add(self, _obj: Any) -> None:
        return

    def flush(self) -> None:
        self.flush_count += 1

    def commit(self) -> None:
        self.commit_count += 1


def test_web_enrich_commits_running_state_before_provider_work(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _RecordingSession()
    run_node = ManagedPipelineRunNode(
        run_id="00000000-0000-0000-0000-000000000001",
        node_key="enrich_rows",
        node_type=ManagedPipelineNodeType.WEB_ENRICH.value,
        status="pending",
        counts={},
    )
    definition_node = ExecutionNode(
        node_key="enrich_rows",
        node_type=ManagedPipelineNodeType.WEB_ENRICH.value,
        config={"query_template": "{company}"},
        dependencies=[],
        enabled=True,
    )
    monkeypatch.setattr(
        enrichment_runtime,
        "_enrichment_input_rows",
        lambda *_args, **_kwargs: [{"company": "Acme"}],
    )

    def search_after_commit(**_kwargs: Any) -> dict[str, list[WebSearchResult]]:
        assert session.flush_count == 1
        assert session.commit_count == 1
        return {"Acme": []}

    monkeypatch.setattr(
        enrichment_runtime,
        "_search_distinct_queries",
        search_after_commit,
    )

    enrichment_runtime.dispatch_enrichment_node(
        session,  # type: ignore[arg-type]
        definition_node=definition_node,
        run_node=run_node,
        run_nodes={},
        now=datetime.now(timezone.utc),
    )

    assert run_node.status == "succeeded"
