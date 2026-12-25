"""Connector job stream downstream-ontology visibility."""

from __future__ import annotations

import uuid

import pytest

from backend.api.jobs import _ontology_downstream_payload
from backend.models.assets.graph_executions import AssetGraphExecution, AssetGraphExecutionStatus
from backend.models.connectors.ingestion_jobs import IngestionJob
from backend.models.events.domain_events import DomainEvent

pytestmark = pytest.mark.api


def _dedupe_key(asset_key: str, partition_key: str, tenant_id: uuid.UUID | None) -> str:
    return f"{tenant_id or 'legacy'}\x1f{asset_key}\x1f{partition_key}"


def test_connector_job_stream_reports_downstream_ontology_status(
    db_session,
    project,
    connector,
    admin_user,
) -> None:
    document_id = uuid.uuid4()
    project.tenant_id = uuid.uuid4()
    db_session.add(project)
    db_session.commit()

    job = IngestionJob(
        project_id=project.id,
        started_by=admin_user.id,
        job_type="connector_sync",
        connector_id=connector.id,
        status="running",
    )
    db_session.add(job)
    db_session.commit()
    db_session.refresh(job)

    db_session.add(
        DomainEvent(
            actor_id=admin_user.id,
            verb="document.chunks.materialized",
            asset_kind="document",
            asset_id=document_id,
            project_id=project.id,
            tenant_id=project.tenant_id,
            payload={
                "source": "ingestion_pipeline",
                "ingestion_job_id": str(job.id),
                "connector_id": str(connector.id),
            },
        )
    )
    db_session.add(
        AssetGraphExecution(
            asset_key="entities",
            partition_key=str(document_id),
            dedupe_key=_dedupe_key("entities", str(document_id), project.tenant_id),
            status=AssetGraphExecutionStatus.RUNNING,
            source="sensor",
            tenant_id=project.tenant_id,
        )
    )
    db_session.add(
        AssetGraphExecution(
            asset_key="document.vectors",
            partition_key=str(document_id),
            dedupe_key=_dedupe_key("document.vectors", str(document_id), project.tenant_id),
            status=AssetGraphExecutionStatus.SUCCEEDED,
            source="sensor",
            tenant_id=project.tenant_id,
        )
    )
    db_session.commit()

    payload = _ontology_downstream_payload(db_session, job)

    assert payload is not None
    assert payload["documents_announced"] == 1
    by_key = {asset["asset_key"]: asset for asset in payload["assets"]}
    assert by_key["entities"]["running"] == 1
    assert by_key["document.vectors"]["succeeded"] == 1
