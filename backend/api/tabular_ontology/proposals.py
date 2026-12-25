"""Proposal and approval routes for tabular ontology mappings."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status

from backend.api.auth.tenant_capabilities import (
    require_project_confined_tenant_capability,
    require_tenant_capability,
)
from backend.api.deps import get_session, parse_actor, verify_project_access
from backend.api.tabular_ontology.common import _mapping_read, _proposal_or_404
from backend.api.tabular_ontology.models import (
    MappingCreate,
    ProposalApprove,
    ProposalCreate,
    ProposalPatch,
)
from backend.api.tabular_ontology.profiles import (
    _connector_default_aggregation,
    _connector_for_datatable,
)
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularOntologyMappingRead,
    TabularOntologyProposalRead,
)
from backend.modules.asset_graph.assets.tabular_ontology import TABULAR_ONTOLOGY_PARTITION_SPEC
from backend.modules.asset_graph.core.dynamic_partitions import add_partition_key
from backend.modules.ontology.tabular_mapping import (
    MappingValidationError,
    _existing_entity_type_names,
    approve_tabular_ontology_proposal,
    create_manual_tabular_mapping,
    latest_tabular_profile,
)
from backend.modules.ontology.tabular_mapping.foreign_targets import (
    require_readable_foreign_targets,
)

router = APIRouter()


def _facade():
    import backend.api.tabular_ontology as facade

    return facade


@router.post(
    "/projects/{project_id}/ontology/tabular/proposals",
    response_model=TabularOntologyProposalRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_tabular_ontology_proposal(
    project_id: uuid.UUID,
    body: ProposalCreate,
    user: AuthUser = Depends(require_tenant_capability("tenant.ontology.manage")),
) -> TabularOntologyProposalRead:
    with get_session() as session:
        project = verify_project_access(session, project_id, user, capability="ontology.build.read")
        table = visible_scoped_row_or_none(session, DataTable, body.datatable_id)
        if table is None or table.project_id != project_id or table.tenant_id != project.tenant_id:
            raise HTTPException(status_code=404, detail="Table not found")
        profile = latest_tabular_profile(session, datatable=table, tenant_id=project.tenant_id)
        if (
            profile is None
            or body.refresh_profile
            or profile.schema_fingerprint != _facade().schema_fingerprint(table)
        ):
            profile = _facade().profile_datatable_for_ontology(
                session,
                datatable=table,
                tenant_id=project.tenant_id,
            )
        # Run the (async) LLM proposer at the handler level so we can
        # ``await`` it directly. The sync ``generate_tabular_ontology_proposal``
        # below accepts the result as a precomputed kwarg and falls
        # back to deterministic rules when it's None. Putting the
        # asyncio.run inside the sync proposer would raise inside
        # FastAPI's already-running event loop.
        llm_config: dict[str, Any] | None = None
        llm_fallback_reason: str | None = None
        if body.use_llm:
            from backend.modules.ontology.llm_proposers.service import propose_mapping_via_llm

            existing = sorted(
                _existing_entity_type_names(
                    session,
                    project_id=project.id,
                    tenant_id=project.tenant_id,
                )
            )
            llm_config, llm_fallback_reason = await propose_mapping_via_llm(
                session,
                datatable=table,
                profile=profile,
                existing_entity_types=existing,
            )
            if body.require_llm and llm_config is None:
                raise HTTPException(
                    status_code=422,
                    detail=llm_fallback_reason or "AI proposal failed.",
                )
        # Seed the proposal's aggregation from the connector's
        # DEFAULT_ENTITY_MODEL so the editor opens with the same option
        # the aggregation-options endpoint marks as "recommended".
        # Without this, the rule layer falls back to row_per_entity and
        # the badge/selection disagree, which is confusing for operators.
        aggregation_default = _connector_default_aggregation(
            _connector_for_datatable(session, datatable=table)
        )
        proposal = _facade().generate_tabular_ontology_proposal(
            session,
            datatable=table,
            profile=profile,
            tenant_id=project.tenant_id,
            actor_id=parse_actor(user),
            llm_config=llm_config,
            llm_fallback_reason=llm_fallback_reason,
            aggregation_default=aggregation_default,
        )
        session.commit()
        session.refresh(proposal)
        return TabularOntologyProposalRead.model_validate(proposal)


@router.post(
    "/projects/{project_id}/ontology/tabular/mappings",
    response_model=TabularOntologyMappingRead,
    status_code=status.HTTP_201_CREATED,
)
def create_tabular_ontology_mapping(
    project_id: uuid.UUID,
    body: MappingCreate,
    user: AuthUser = Depends(require_project_confined_tenant_capability("tenant.ontology.manage")),
) -> TabularOntologyMappingRead:
    """Create and activate a mapping from an operator-authored config.

    The proposal endpoint is still the audit primitive for generated
    suggestions, but manual UI flows should not need to generate a
    rule-based proposal just to unlock approval. This endpoint records
    a short manual proposal row, stamps the current schema fingerprint,
    and reuses the normal approval path so entity/relationship type
    creation, validation, versioning, and supersede behaviour stay
    identical.
    """
    with get_session() as session:
        project = verify_project_access(session, project_id, user, capability="ontology.build.read")
        table = visible_scoped_row_or_none(session, DataTable, body.datatable_id)
        if table is None or table.project_id != project_id or table.tenant_id != project.tenant_id:
            raise HTTPException(status_code=404, detail="Table not found")
        try:
            require_readable_foreign_targets(
                session,
                user_or_id=user,
                project_id=project.id,
                mapping_config=body.mapping_config or {},
            )
            mapping = create_manual_tabular_mapping(
                session,
                datatable=table,
                project_id=project.id,
                tenant_id=project.tenant_id,
                actor_id=parse_actor(user),
                mapping_config=body.mapping_config or {},
                title=f"{table.display_name} manual ontology mapping",
                proposed_by="manual",
            )
        except MappingValidationError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        session.commit()
        session.refresh(mapping)
        return _mapping_read(session, mapping=mapping, datatable=table, project=project)


@router.get(
    "/ontology/tabular/proposals/{proposal_id}",
    response_model=TabularOntologyProposalRead,
)
def get_tabular_ontology_proposal(
    proposal_id: uuid.UUID,
    user: AuthUser = Depends(require_tenant_capability("tenant.ontology.manage")),
) -> TabularOntologyProposalRead:
    with get_session() as session:
        proposal, _table, _project = _proposal_or_404(
            session,
            proposal_id=proposal_id,
            user=user,
        )
        return TabularOntologyProposalRead.model_validate(proposal)


@router.patch(
    "/ontology/tabular/proposals/{proposal_id}",
    response_model=TabularOntologyProposalRead,
)
def update_tabular_ontology_proposal(
    proposal_id: uuid.UUID,
    body: ProposalPatch,
    user: AuthUser = Depends(require_tenant_capability("tenant.ontology.manage")),
) -> TabularOntologyProposalRead:
    with get_session() as session:
        proposal, _table, _project = _proposal_or_404(
            session,
            proposal_id=proposal_id,
            user=user,
        )
        if body.title is not None:
            proposal.title = body.title
        if body.proposal is not None:
            proposal.proposal = body.proposal
        if body.mapping_config is not None:
            proposal.mapping_config = body.mapping_config
        if body.status is not None:
            if body.status not in {"draft", "rejected", "archived"}:
                raise HTTPException(status_code=422, detail="Unsupported proposal status")
            proposal.status = body.status
        session.add(proposal)
        session.commit()
        session.refresh(proposal)
        return TabularOntologyProposalRead.model_validate(proposal)


@router.post(
    "/ontology/tabular/proposals/{proposal_id}/approve",
    response_model=TabularOntologyMappingRead,
)
def approve_tabular_proposal(
    proposal_id: uuid.UUID,
    body: ProposalApprove,
    user: AuthUser = Depends(require_tenant_capability("tenant.ontology.manage")),
) -> TabularOntologyMappingRead:
    with get_session() as session:
        proposal, table, project = _proposal_or_404(
            session,
            proposal_id=proposal_id,
            user=user,
        )
        if body.allow_stale_schema:
            raise HTTPException(
                status_code=422,
                detail=(
                    "Refresh the ontology profile before approval; "
                    "stale schemas cannot be approved."
                ),
            )
        try:
            require_readable_foreign_targets(
                session,
                user_or_id=user,
                project_id=project.id,
                mapping_config=body.mapping_config or proposal.mapping_config or {},
            )
            mapping = approve_tabular_ontology_proposal(
                session,
                proposal=proposal,
                datatable=table,
                tenant_id=project.tenant_id,
                actor_id=parse_actor(user),
                mapping_config=body.mapping_config,
                allow_stale_schema=False,
            )
        except MappingValidationError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        add_partition_key(session, TABULAR_ONTOLOGY_PARTITION_SPEC, str(mapping.id))
        session.commit()
        session.refresh(mapping)
        return _mapping_read(session, mapping=mapping, datatable=table, project=project)
