"""Shared helpers for connector API tests."""

# ruff: noqa: F401

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, AsyncIterator
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.core.connectors.security.crypto import decrypt_credentials
from backend.core.connectors.sources.base import Source, Stream, StreamRecord, SyncMode
from backend.core.connectors.sources.spec import ConfigSpec
from backend.core.ontology.provenance.properties import record_entity_property_provenance
from backend.core.storage.base import FileInfo
from backend.models.assets.edges import AssetEdge
from backend.models.assets.materializations import AssetMaterialization
from backend.models.audit.logs import AuditLog
from backend.models.connectors.configs import ConnectorConfig
from backend.models.connectors.stream_states import ConnectorStreamState
from backend.models.documents.documents import Document, DocumentChunk
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_document_contributions import EntityDocumentContribution
from backend.models.knowledge.ontology_property_provenance import OntologyPropertyProvenance
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    EntityTimeSeriesPropertyRef,
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
    TabularOntologyProfile,
    TabularOntologyProposal,
)
from backend.models.workspaces.network import NetworkWorkspace
from backend.models.workspaces.network_mappings import NetworkMapping
from backend.modules.assets import AssetKind
from backend.modules.ontology.projection.contract import start_projection_run

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


class _PreviewEndpointFakeStream(Stream):
    name = "files"
    primary_key = "path"
    state_mode = "external"

    async def read_records(
        self,
        sync_mode: SyncMode,
        stream_state: dict[str, Any] | None = None,
    ) -> AsyncIterator[StreamRecord]:
        del sync_mode, stream_state
        file_info = FileInfo(
            path="new-provider-id",
            name="report.pdf",
            size=64,
            modified_at=datetime(2026, 4, 1, tzinfo=timezone.utc),
            mime_type="application/pdf",
            content_hash="provider-md5",
            provider_ancestry=[{"id": "folder-1", "name": "Studies"}],
        )
        yield StreamRecord(data=file_info.model_dump(), file_info=file_info)


class _PreviewEndpointFakeSource(Source):
    connector_type = "google_drive"

    def check_connection(self) -> tuple[bool, str | None]:
        return True, None

    def streams(self) -> list[Stream]:
        return [_PreviewEndpointFakeStream()]

    @classmethod
    def spec(cls) -> ConfigSpec:
        return ConfigSpec(
            connector_type=cls.connector_type,
            display_name="Fake Drive",
            config_schema={"type": "object", "properties": {}},
        )


__all__ = [name for name in globals() if not name.startswith("__")]
