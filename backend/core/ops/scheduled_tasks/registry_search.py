"""Periodic tasks that keep search indexes current."""

from __future__ import annotations

from typing import Any

from backend.core.ops.scheduled_tasks.base import PeriodicTask, resolve_cron


def search_tasks(settings: Any) -> list[PeriodicTask]:
    """Build the search indexing periodic tasks."""
    # Handlers pull in the asset graph and search stack; import them lazily.
    from backend.core.ops.tasks.search.index import run_scheduled_search_index
    from backend.core.ops.tasks.search.workspace_index import run_scheduled_workspace_index
    from backend.modules.asset_graph.assets.document_vector_queue import (
        queue_documents_awaiting_search_model,
    )

    return [
        PeriodicTask(
            name="search_index_2m",
            description=(
                "Sweep recent domain_events and upsert OpenSearch docs "
                "for every distinct asset touched; no-op when "
                "opensearch_enabled=false"
            ),
            cron=resolve_cron("*/2 * * * *", settings.scheduled_search_index_cron),
            handler=run_scheduled_search_index,
            enabled=settings.scheduled_search_index_enabled,
        ),
        PeriodicTask(
            name="workspace_index_2m",
            description=(
                "Sweep recent document_workspace events and re-embed "
                "changed workspaces into pgvector. Skip-on-unchanged "
                "via materialized_text_indexed_hash means runs are free when "
                "text didn't change. Off by default — flip from "
                "Admin → Config once an embedder is configured."
            ),
            cron=resolve_cron("*/2 * * * *", settings.scheduled_workspace_index_cron),
            handler=run_scheduled_workspace_index,
            enabled=settings.scheduled_workspace_index_enabled,
        ),
        PeriodicTask(
            name="pending_embedding_2m",
            description=(
                "Queue search indexing for documents uploaded while their "
                "organization had no search model, once it has one"
            ),
            cron=resolve_cron("*/2 * * * *", settings.scheduled_pending_embedding_cron),
            handler=queue_documents_awaiting_search_model,
            enabled=settings.scheduled_pending_embedding_enabled,
        ),
    ]


__all__ = ["search_tasks"]
