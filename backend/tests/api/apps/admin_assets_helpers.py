"""Tests for the admin asset-registry endpoints."""

# ruff: noqa: F401

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, col, select

from backend.models.assets.edges import AssetEdge
from backend.models.assets.graph_executions import AssetGraphExecution, AssetGraphExecutionStatus
from backend.models.assets.materializations import AssetMaterialization
from backend.models.audit.logs import AuditLog
from backend.models.documents.documents import Document
from backend.models.projects.projects import Project
from backend.models.workspaces.network_graph_projections import NetworkGraphProjection
from backend.modules.asset_graph.assets.document_chunks import DOCUMENTS_PARTITION_SPEC
from backend.modules.asset_graph.core.dynamic_partitions import add_partition_key, has_partition_key
from backend.modules.assets.types import AssetKind

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


# ---------------------------------------------------------------------
# /admin/assets — list
# ---------------------------------------------------------------------

__all__ = [name for name in globals() if not name.startswith("__")]
