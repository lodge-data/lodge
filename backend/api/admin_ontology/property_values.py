"""Canonical property definitions + value-alias curation.

The scalar half of payload dedup: entity-valued fields become entities (er-v4)
and resolve through entity resolution, but plain payload values drift in
spelling ("WI" / "Wisconsin" / "wisconsin"). One merge decision teaches the
canonical definition a ``value_aliases`` entry, retroactively re-syncs every
typed row carrying a merged spelling (the JSONB display model keeps the
document's verbatim value; ``value_text`` - the filter/facet surface - becomes
canonical), and future extractions normalize at write time. Same flywheel
doctrine as type/predicate/key binding: the operator decides, one decision
upgrades the corpus, nothing is auto-merged.
"""

from __future__ import annotations

import uuid

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field
from sqlmodel import col

from backend.api.auth import get_current_user
from backend.api.deps import get_session, verify_project_access, verify_project_capability
from backend.core.auth.base import AuthUser
from backend.models.knowledge.ontology_property_definitions import (
    OntologyPropertyDefinition,
)
from backend.modules.ontology.property_values.merge import (
    PropertyNotFoundError,
    PropertyValueMergeError,
    merge_property_value_spellings,
    merge_proposal_preview,
)
from backend.modules.ontology.property_values.merge_proposal_cache import (
    MergeProposalsPending,
    MergeProposalsTimedOut,
    merge_proposals,
)

router = APIRouter(prefix="/admin/ontology", tags=["admin", "ontology"])


class PropertyDefinitionRead(BaseModel):
    id: uuid.UUID
    name: str
    display_name: str | None
    value_type: str
    enum_values: list[str]
    aliases: list[str]
    value_aliases: dict[str, str]
    description: str | None


@router.get("/property-definitions", response_model=list[PropertyDefinitionRead])
def list_property_definitions(
    project_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> list[PropertyDefinitionRead]:
    """Every canonical property definition for the project, aliases included."""

    with get_session() as session:
        verify_project_capability(session, project_id, user, "ontology.schema.read")
        project = verify_project_access(session, project_id, user)
        rows = session.scalars(
            sa.select(OntologyPropertyDefinition)
            .where(col(OntologyPropertyDefinition.project_id) == project.id)
            .order_by(col(OntologyPropertyDefinition.name))
        ).all()
        return [
            PropertyDefinitionRead(
                id=row.id,
                name=row.name,
                display_name=row.display_name,
                value_type=row.value_type,
                enum_values=[str(v) for v in (row.enum_values or [])],
                aliases=[str(a) for a in (row.aliases or [])],
                value_aliases={str(k): str(v) for k, v in (row.value_aliases or {}).items()},
                description=row.description,
            )
            for row in rows
        ]


class PropertyValueMerge(BaseModel):
    project_id: uuid.UUID
    property_name: str = Field(max_length=128)
    canonical_value: str = Field(min_length=1, max_length=512)
    values: list[str] = Field(min_length=1, max_length=64)


class PropertyValueMergeResponse(BaseModel):
    aliases_learned: int
    entities_resynced: int
    relationships_resynced: int


@router.post("/property-values/merge", response_model=PropertyValueMergeResponse)
def merge_property_values(
    body: PropertyValueMerge,
    user: AuthUser = Depends(get_current_user),
) -> PropertyValueMergeResponse:
    """Merge observed value spellings into one canonical value.

    Delegates to :func:`merge_property_value_spellings` (shared with the
    Ontology Studio agent tool); see its docstring for the semantics.
    """
    with get_session() as session:
        verify_project_capability(session, body.project_id, user, "ontology.schema.value_merge")
        project = verify_project_access(session, body.project_id, user)
        try:
            result = merge_property_value_spellings(
                session,
                project=project,
                property_name=body.property_name,
                canonical_value=body.canonical_value,
                values=body.values,
                actor=user,
            )
        except PropertyNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except PropertyValueMergeError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        session.commit()
        return PropertyValueMergeResponse(
            aliases_learned=result.aliases_learned,
            entities_resynced=result.entities_resynced,
            relationships_resynced=result.relationships_resynced,
        )


class MergeProposalValue(BaseModel):
    value: str
    count: int


class MergeProposal(BaseModel):
    property_name: str
    values: list[MergeProposalValue]
    suggested_canonical: str
    reason: str  # categorical: case_variants | punctuation_variants


@router.get(
    "/property-values/merge-proposals",
    response_model=list[MergeProposal],
    responses={503: {"description": "Still being computed; retry after the Retry-After seconds."}},
)
def list_merge_proposals(
    project_id: uuid.UUID,
    response: Response,
    user: AuthUser = Depends(get_current_user),
) -> list[MergeProposal]:
    """Likely-duplicate value spellings; see :func:`compute_merge_proposals`.

    A large project's proposals are computed in the background: until they are
    ready this answers 503 with ``Retry-After``.
    """

    with get_session() as session:
        verify_project_capability(session, project_id, user, "ontology.schema.read")
        project = verify_project_access(session, project_id, user)
        try:
            proposals = merge_proposals(session, project)
        except MergeProposalsPending as pending:
            raise HTTPException(
                status_code=503,
                detail=str(pending),
                headers={"Retry-After": str(pending.retry_after)},
            ) from None
        except MergeProposalsTimedOut as timed_out:
            raise HTTPException(status_code=504, detail=str(timed_out)) from None
        preview = merge_proposal_preview(project.id)
        response.headers["X-Lodge-Merge-Proposals-Preview"] = "true"
        response.headers["X-Lodge-Merge-Proposals-Distinct-Value-Limit"] = str(
            preview["distinct_value_limit"]
        )
        response.headers["Link"] = (
            f'<{preview["source_records_url"]}>; rel="alternate"; title="Source records"'
        )
        return [MergeProposal.model_validate(item) for item in proposals]
