"""Generated ontology stress fixture orchestration."""

from __future__ import annotations

import time
import uuid
from typing import Any

from sqlmodel import Session

from backend.core.network.projections.store import invalidate_network_graph_projection_cache
from backend.models.knowledge.identity_resolution import IdentityNamespace
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.contracts import seed_identity_namespaces
from backend.modules.ontology.identity_resolution.revisions.revisions import (
    ensure_baseline_entity_graph_revision,
    refresh_entity_graph_revision_metadata,
)
from backend.modules.ontology.stress_fixture.asset_boundary import (
    STRESS_ASSET_PERSON,
    materialize_asset_boundary_lane,
)
from backend.modules.ontology.stress_fixture.config import (
    OntologyStressFixtureConfig,
    validate_stress_fixture_config,
)
from backend.modules.ontology.stress_fixture.entity_types import _ensure_entity_types
from backend.modules.ontology.stress_fixture.relationship_types import _ensure_relationship_types
from backend.modules.ontology.stress_fixture.resolution_contracts import (
    _ensure_resolution_contracts,
)
from backend.modules.ontology.stress_fixture.rows import fixture_counts, insert_fixture_rows
from backend.modules.ontology.stress_fixture.semantic import (
    materialize_semantic_fact_lift_lane,
)
from backend.modules.ontology.stress_fixture.sql import (
    DERIVED_MENTION,
    SOURCE_ASSET_KIND,
    STRESS_AUTHOR,
    STRESS_AUTHORSHIP_FACT,
    STRESS_DOCUMENT_INSTITUTION,
    STRESS_INSTITUTION,
    STRESS_PUBLICATION,
    install_sql_helpers,
)
from backend.modules.ontology.stress_fixture.unstructured import (
    materialize_unstructured_document_lane,
)


def create_ontology_stress_fixture(
    session: Session,
    *,
    config: OntologyStressFixtureConfig,
    progress_callback: Any = None,
) -> dict[str, Any]:
    """Create a source-backed, contract-backed ontology stress fixture."""

    validate_stress_fixture_config(config)
    project = session.get(Project, config.project_id)
    if project is None:
        raise ValueError("project not found")

    started = time.perf_counter()
    install_sql_helpers(session)
    namespaces = _namespace_map(seed_identity_namespaces(session, tenant_id=project.tenant_id))
    _ensure_entity_types(session, project=project)
    _ensure_relationship_types(session, project=project)
    contracts = _ensure_resolution_contracts(session, project=project, config=config)
    _assert_batch_empty(session, project=project, batch_tag=config.batch_tag)
    semantic_fact_lift = materialize_semantic_fact_lift_lane(
        session,
        project=project,
        config=config,
        progress_callback=progress_callback,
    )
    counts, sql_stage_timings = insert_fixture_rows(
        session,
        project=project,
        config=config,
        namespaces=namespaces,
        progress_callback=progress_callback,
    )
    unstructured_documents = materialize_unstructured_document_lane(
        session,
        project=project,
        config=config,
        namespaces=namespaces,
        progress_callback=progress_callback,
    )
    asset_boundary = materialize_asset_boundary_lane(
        session,
        project=project,
        config=config,
        progress_callback=progress_callback,
    )
    revision = ensure_baseline_entity_graph_revision(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
    )
    refresh_entity_graph_revision_metadata(session, revision=revision)
    invalidated_projections = invalidate_network_graph_projection_cache(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    session.flush()
    return {
        "project": {
            "id": str(project.id),
            "tenant_id": str(project.tenant_id) if project.tenant_id else None,
            "name": project.name,
        },
        "batch_tag": config.batch_tag,
        "source_asset_kind": SOURCE_ASSET_KIND,
        "source_asset_id": str(config.effective_source_asset_id),
        "duration_sec": round(time.perf_counter() - started, 3),
        "counts": counts,
        "sql_stage_timings_sec": sql_stage_timings,
        "semantic_fact_lift": semantic_fact_lift,
        "unstructured_documents": unstructured_documents,
        "asset_boundary": asset_boundary,
        "contracts": {
            entity_type: {
                "id": str(contract.id),
                "version": contract.version,
                "strategy": contract.strategy,
                "hard_identifier_namespaces": list(contract.hard_identifier_namespaces or []),
                "activation_gate_config": dict(contract.activation_gate_config or {}),
            }
            for entity_type, contract in contracts.items()
        },
        "active_entity_graph_revision_id": str(revision.id),
        "invalidated_network_projections": invalidated_projections,
    }


def _namespace_map(rows: list[IdentityNamespace]) -> dict[str, uuid.UUID]:
    namespaces = {row.name: row.id for row in rows}
    missing = {"orcid", "doi", "pmid", "ror_id", "wikidata_qid"} - set(namespaces)
    if missing:
        raise RuntimeError(f"identity namespace seed failed: {sorted(missing)!r}")
    return namespaces


def _assert_batch_empty(session: Session, *, project: Project, batch_tag: str) -> None:
    counts = fixture_counts(session, project=project, batch_tag=batch_tag)
    existing = sum(counts.values())
    if existing:
        raise ValueError(
            f"stress fixture batch {batch_tag!r} already exists with {existing} rows; "
            "use a new batch_tag"
        )


def _fixture_counts(
    session: Session,
    *,
    project: Project,
    batch_tag: str,
) -> dict[str, int]:
    return fixture_counts(session, project=project, batch_tag=batch_tag)


__all__ = [
    "DERIVED_MENTION",
    "SOURCE_ASSET_KIND",
    "STRESS_ASSET_PERSON",
    "STRESS_AUTHOR",
    "STRESS_AUTHORSHIP_FACT",
    "STRESS_DOCUMENT_INSTITUTION",
    "STRESS_INSTITUTION",
    "STRESS_PUBLICATION",
    "OntologyStressFixtureConfig",
    "create_ontology_stress_fixture",
]
