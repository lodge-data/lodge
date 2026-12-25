"""Connector-root lineage helpers.

Connectors are not gallery assets, but they are lineage roots: every
DataTable or Document produced by a connector sync should trace back
to the ConnectorConfig that read the external source.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from sqlmodel import Session

from backend.models.connectors.configs import ConnectorConfig
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.lineage import record_edge

logger = logging.getLogger(__name__)

_EDGE_TYPE_CONNECTOR_OUTPUT = "produces"


def emit_connector_output_lineage(
    session: Session,
    *,
    connector_config_id: uuid.UUID | None,
    project_id: uuid.UUID,
    downstream_kind: AssetKind,
    downstream_id: uuid.UUID,
    source_path: str | None = None,
    source_filename: str | None = None,
    source_url: str | None = None,
    locator: dict[str, Any] | None = None,
    downstream_locator: dict[str, Any] | None = None,
) -> None:
    """Emit ``connector -> downstream asset`` for connector-ingested assets.

    The caller owns SAVEPOINT/commit isolation. This helper validates that
    the connector exists in the same project before writing the edge so a
    stale or hand-edited ``connector_config_id`` cannot create cross-project
    lineage.

    ``locator`` / ``downstream_locator`` narrow the edge to one upstream
    record and the downstream rows it produced (for example one fetched
    event and the table rows carrying its id). Each distinct pair is its
    own edge; re-emitting the same pair is a no-op.
    """

    if connector_config_id is None:
        return
    connector = session.get(ConnectorConfig, connector_config_id)
    if connector is None:
        logger.warning(
            "connector lineage skipped: connector_config_id=%s not found for %s/%s",
            connector_config_id,
            downstream_kind.value,
            downstream_id,
        )
        return
    project = session.get(Project, project_id)
    if project is None:
        raise ValueError("project not found for connector lineage")
    if project.tenant_id is None:
        raise ValueError("project tenant_id missing for connector lineage")
    if connector.project_id != project_id:
        logger.warning(
            "connector lineage skipped: connector=%s project=%s does not match downstream "
            "%s/%s project=%s",
            connector.id,
            connector.project_id,
            downstream_kind.value,
            downstream_id,
            project_id,
        )
        return
    if connector.tenant_id != project.tenant_id:
        logger.warning(
            "connector lineage skipped: connector=%s tenant=%s does not match project %s tenant=%s",
            connector.id,
            connector.tenant_id,
            project_id,
            project.tenant_id,
        )
        return

    metadata: dict[str, Any] = {
        "source": "connector_sync",
        "connector_type": connector.connector_type,
    }
    if source_path:
        metadata["source_path"] = source_path
    if source_filename:
        metadata["source_filename"] = source_filename
    if source_url:
        metadata["source_url"] = source_url

    record_edge(
        session,
        upstream_kind=AssetKind.CONNECTOR,
        upstream_id=connector.id,
        downstream_kind=downstream_kind,
        downstream_id=downstream_id,
        edge_type=_EDGE_TYPE_CONNECTOR_OUTPUT,
        edge_metadata=metadata,
        tenant_id=project.tenant_id,
        locator=locator,
        downstream_locator=downstream_locator,
    )


__all__ = ["emit_connector_output_lineage"]
