"""Caller-specific source admission and integrity rechecks for cohort reads."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Sequence

from sqlmodel import Session

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.modules.ontology.timeseries.cohort import CohortSource, discover_cached_cohort_sources
from backend.modules.ontology.timeseries.source_admission import admitted_summary_sources
from backend.modules.ontology.timeseries.summary import HistorySummaryRequest
from backend.modules.ontology.timeseries.summary_integrity import (
    IntegrityProof,
    require_integrity,
)
from backend.modules.ontology.timeseries.summary_projection_wait import warming_error


@dataclass(frozen=True)
class RestrictedCohortSources:
    project_id: uuid.UUID
    tenant_id: uuid.UUID | None
    property_names: tuple[str, ...]
    request: HistorySummaryRequest
    group_filters: dict[str, list[str]]
    proof: IntegrityProof
    sources: tuple[CohortSource, ...]
    denied_fields: tuple[str, ...]

    def verify(self, session: Session) -> None:
        """Refuse a result if its data or source permissions changed while computing."""
        # Discovery revalidates the proof before reading any source.
        sources, denied = _read_sources(
            session,
            project_id=self.project_id,
            tenant_id=self.tenant_id,
            property_names=self.property_names,
            request=self.request,
            group_filters=self.group_filters,
            proof=self.proof,
        )
        if tuple(sources) != self.sources or tuple(denied) != self.denied_fields:
            raise warming_error()


def _read_sources(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    property_names: Sequence[str],
    request: HistorySummaryRequest,
    group_filters: dict[str, list[str]],
    proof: IntegrityProof,
) -> tuple[list[CohortSource], list[str]]:
    sources = discover_cached_cohort_sources(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        property_names=property_names,
        request=request,
        group_filters=group_filters,
        integrity_proof=proof,
    )
    return admitted_summary_sources(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        sources=sources,
        property_names=property_names,
        required={request.anchor_property, *request.group_by},
    )


def restricted_cohort_sources(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    property_names: Sequence[str],
    request: HistorySummaryRequest,
    group_filters: dict[str, list[str]],
) -> RestrictedCohortSources:
    proof = require_integrity(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        branch_id=current_project_branch_id(),
        property_names=property_names,
    )
    sources, denied = _read_sources(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        property_names=property_names,
        request=request,
        group_filters=group_filters,
        proof=proof,
    )
    return RestrictedCohortSources(
        project_id,
        tenant_id,
        tuple(property_names),
        request,
        group_filters,
        proof,
        tuple(sources),
        tuple(denied),
    )
