"""Explicit extraction authorization for source fixtures that exercise runnable work."""

from __future__ import annotations

from sqlmodel import Session, select

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.models.documents.documents import Document
from backend.models.knowledge.identity_resolution import EntityResolutionContract
from backend.models.knowledge.ontology_projection_policies import OntologyProjectionPolicy
from backend.models.projects.projects import get_project_tenant_id


def configure_document_extraction(
    session: Session, document: Document, *, target_asset_key: str = "entities"
) -> None:
    branch_id = current_project_branch_id()
    tenant_id = get_project_tenant_id(session, document.project_id)
    session.add(
        OntologyProjectionPolicy(
            tenant_id=tenant_id,
            project_id=document.project_id,
            project_branch_id=branch_id,
            source_asset_kind="document",
            source_asset_id=document.id,
            target_asset_key=target_asset_key,
            metadata_json={
                "ontology_contract_mode": "entities_only",
                "entity_type_scope": "unbounded",
                "allowed_entity_types": [],
            },
        )
    )
    existing = session.exec(
        select(EntityResolutionContract).where(
            EntityResolutionContract.project_id == document.project_id,
            EntityResolutionContract.entity_type_name == "*",
            EntityResolutionContract.project_branch_id == branch_id,
        )
    ).first()
    if existing is None:
        session.add(
            EntityResolutionContract(
                tenant_id=tenant_id,
                project_id=document.project_id,
                project_branch_id=branch_id,
                entity_type_name="*",
                strategy="deterministic_only",
            )
        )
    session.flush()
