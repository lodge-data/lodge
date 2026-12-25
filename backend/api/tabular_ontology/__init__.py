"""Admin-gated tabular ontology mapping endpoints."""

from __future__ import annotations

from fastapi import APIRouter

from backend.api.tabular_ontology.identifier_targets import router as identifier_target_router
from backend.api.tabular_ontology.mappings import router as mapping_router
from backend.api.tabular_ontology.profiles import router as profile_router
from backend.api.tabular_ontology.proposals import router as proposal_router
from backend.api.tabular_ontology.purge import router as purge_router
from backend.api.tabular_ontology.refresh_pause import router as refresh_pause_router
from backend.api.tabular_ontology.repairs import router as repair_router
from backend.api.tabular_ontology.source_writeback import router as source_writeback_router
from backend.core.tables.duckdb import query_datatable
from backend.modules.ontology.tabular_mapping import (
    generate_tabular_ontology_proposal,
    profile_datatable_for_ontology,
    schema_fingerprint,
)

router = APIRouter(tags=["ontology", "tabular"])
router.include_router(profile_router)
router.include_router(proposal_router)
router.include_router(mapping_router)
router.include_router(identifier_target_router)
router.include_router(purge_router)
router.include_router(refresh_pause_router)
router.include_router(repair_router)
router.include_router(source_writeback_router)

__all__ = [
    "generate_tabular_ontology_proposal",
    "profile_datatable_for_ontology",
    "query_datatable",
    "router",
    "schema_fingerprint",
]
