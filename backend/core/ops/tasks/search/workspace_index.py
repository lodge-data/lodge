"""Scheduled workspace indexer — sweeps domain_events for document
workspace updates and re-embeds the changed ones into pgvector.

No-op when either the embedder or the vector store hasn't been wired
up by the app's startup hook (``set_research_providers`` in
``backend.api.research.router``). The scheduler invokes us unconditionally
so flipping ``scheduled_workspace_index_enabled`` from Admin → Config
takes effect on the next tick without a process restart.
"""

from __future__ import annotations

import logging

from sqlmodel import Session

from backend.api.research.router import _embedder, _vectors
from backend.modules.document_workspaces.indexing import (
    dispatch_recent_workspace_events,
)

logger = logging.getLogger(__name__)


def run_scheduled_workspace_index(session: Session) -> None:
    # ``_embedder`` / ``_vectors`` are module-level globals populated
    # by ``set_research_providers`` during app startup. They stay None
    # in deployments that haven't configured an embedding provider —
    # ``dispatch_recent_workspace_events`` short-circuits to a clean
    # no-op in that case, which is what we want. We deliberately do
    # NOT raise / log-warn here because the task fires every 2 min and
    # an unconfigured deployment would flood the log otherwise.
    result = dispatch_recent_workspace_events(session, _embedder, _vectors)
    if result.reindexed or result.deleted_empty or result.failed:
        logger.info(
            "Scheduled workspace index: considered=%d reindexed=%d "
            "skipped_unchanged=%d deleted_empty=%d failed=%d",
            result.considered,
            result.reindexed,
            result.skipped_unchanged,
            result.deleted_empty,
            result.failed,
        )
