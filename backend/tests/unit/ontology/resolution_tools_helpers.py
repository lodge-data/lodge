"""Regression coverage for governed agent entity commits."""

# ruff: noqa: F401

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session, col, select

from backend.core.ontology.agents import corpus as semantic_corpus
from backend.core.ontology.agents import semantic as semantic_agent
from backend.core.ontology.resolution.tools import CommitEntityTool, SearchRegistryTool
from backend.core.vectors.base import VectorSearchResult
from backend.models.documents.documents import Document, DocumentChunk
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_document_contributions import EntityDocumentContribution
from backend.models.knowledge.entity_resolution_decisions import EntityResolutionDecision
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.identity_resolution import EntityResolutionContract
from backend.models.knowledge.ontology_entity_contributions import OntologyEntityContribution
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.knowledge.ontology_property_provenance import OntologyPropertyProvenance
from backend.models.projects.projects import Project

pytestmark = pytest.mark.unit


def _add_document_chunk(
    db_session: Session,
    *,
    project: Project,
    document: Document,
    content: str = "Source text.",
) -> uuid.UUID:
    chunk_id = uuid.uuid4()
    db_session.add(
        DocumentChunk(
            id=chunk_id,
            tenant_id=project.tenant_id,
            document_id=document.id,
            chunk_index=0,
            content=content,
        )
    )
    return chunk_id


__all__ = [name for name in globals() if not name.startswith("__")]
