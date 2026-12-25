"""Fail-closed document extraction admission before cleanup or model work."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Any

from sqlmodel import Session, col, select

from backend.models.documents.documents import Document
from backend.models.projects.projects import Project, get_project_tenant_id
from backend.modules.assets import AssetKind
from backend.modules.ontology.asset_contracts.batch_context import OntologyContractBatchContext
from backend.modules.ontology.asset_contracts.service import (
    compile_ontology_contract,
    record_blocked_ontology_projection_for_asset,
)
from backend.modules.ontology.asset_contracts.types import OntologyAssetContract


def require_document_extraction_contract(
    session: Session,
    document: Document,
    *,
    metadata: Mapping[str, Any],
    error_cls: type[Exception] = ValueError,
) -> OntologyAssetContract:
    contract = compile_ontology_contract(
        session,
        project_id=document.project_id,
        source_asset_kind=AssetKind.DOCUMENT,
        source_asset_id=document.id,
        target_asset_key="entities",
    )
    if contract.status == "ready":
        return contract
    reason = "; ".join(contract.blocking_errors) or "Extraction is disabled for this document."
    if document.project_id is not None:
        record_blocked_ontology_projection_for_asset(
            session,
            tenant_id=get_project_tenant_id(session, document.project_id),
            project_id=document.project_id,
            source_asset_kind=AssetKind.DOCUMENT,
            source_asset_id=document.id,
            contract=contract,
            trigger_kind="asset_graph",
            metadata=metadata,
        )
        session.commit()
    raise error_cls(reason)


def contract_ready_document_ids(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    document_ids: list[uuid.UUID],
) -> list[uuid.UUID]:
    """Filter an already project/branch-scoped source list without per-source queries."""
    if not document_ids:
        return []
    project = session.get(Project, project_id)
    if project is None or project.tenant_id != tenant_id:
        return []
    if len(document_ids) == 1:
        document = session.get(Document, document_ids[0])
        if document is None or document.project_id != project_id:
            return []
        contract = compile_ontology_contract(
            session,
            project_id=project_id,
            source_asset_kind=AssetKind.DOCUMENT,
            source_asset_id=document.id,
            target_asset_key="entities",
        )
        return [document.id] if contract.status == "ready" else []
    documents: list[Document] = []
    for offset in range(0, len(document_ids), 1000):
        documents.extend(
            session.exec(
                select(Document).where(
                    col(Document.id).in_(document_ids[offset : offset + 1000]),
                    Document.project_id == project_id,
                )
            ).all()
        )
    batch = OntologyContractBatchContext.load(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        documents=documents,
    )
    ready = {
        document.id
        for document in documents
        if compile_ontology_contract(
            session,
            project_id=project_id,
            source_asset_kind=AssetKind.DOCUMENT,
            source_asset_id=document.id,
            target_asset_key="entities",
            batch_context=batch,
        ).status
        == "ready"
    }
    return [document_id for document_id in document_ids if document_id in ready]
