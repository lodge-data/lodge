"""Resolve source identifiers to the entities that answer to them today."""

from __future__ import annotations

import uuid
from dataclasses import replace
from typing import Annotated, Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlmodel import Session

from backend.api.auth import get_current_user
from backend.api.deps import get_session, verify_project_capability
from backend.api.ontology.entity_hydration import hydrate_entity_rows
from backend.api.ontology.entity_read_policy import (
    enforce_entity_content_read,
    record_entity_content_disclosure,
)
from backend.core.auth.base import AuthUser
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.identifier_claims.resolution import (
    MAX_RESOLVE_VALUES,
    IdentifierCandidate,
    TooManyClaimsError,
    normalize_values,
    resolve_identifier_values,
)
from backend.modules.ontology.identity_resolution.types_constants import (
    InvalidIdentityNamespaceError,
)
from backend.modules.ontology.identity_resolution.types_identifiers import (
    normalize_namespace_name,
)
from backend.modules.ontology.read_model_entities import project_tenant_id
from backend.modules.permissions.data_access.record_admission import hidden_ids

router = APIRouter()

IdentifierValue = Annotated[str, StringConstraints(min_length=1, max_length=512)]
MatchedVia = Literal["direct", "merged_member"]
ResolutionStatus = Literal["resolved", "ambiguous", "unresolved"]
UnresolvedReason = Literal["no_live_match", "invalid_value"]


class IdentifierResolveRequest(BaseModel):
    # Source ids are often numeric; accept them as JSON numbers too.
    model_config = ConfigDict(coerce_numbers_to_str=True)

    namespace: str = Field(
        min_length=1,
        max_length=80,
        description=(
            "Identifier namespace, as recorded on the entity's identifier claims "
            "(for example `court_metrics_team_id`). Known aliases are accepted."
        ),
    )
    values: list[IdentifierValue] = Field(
        min_length=1,
        max_length=MAX_RESOLVE_VALUES,
        description=(
            f"Up to {MAX_RESOLVE_VALUES:,} identifier values. Each is normalized the way "
            "claims are stored (trimmed, case-folded where the namespace is case-insensitive)."
        ),
    )
    entity_type: Optional[str] = Field(
        default=None,
        max_length=200,
        description="Only report entities of this type. Omit to match any type.",
    )


class IdentifierMatch(BaseModel):
    entity_id: uuid.UUID = Field(description="The visible entity that answers to the value.")
    entity_type: str
    canonical_name: Optional[str] = None
    matched_via: MatchedVia = Field(
        description=(
            "`direct`: the entity carries the identifier itself. `merged_member`: only "
            "an entity merged into it carried the identifier."
        )
    )
    merged_member_ids: list[uuid.UUID] = Field(
        description=(
            "Entities merged into this one that carry the identifier. Also listed when "
            "`matched_via` is `direct` and a merged member carries the same value."
        )
    )


class IdentifierResolveItem(BaseModel):
    value: str = Field(description="The value exactly as submitted.")
    normalized_value: Optional[str] = Field(
        description="The stored form it was looked up as; null when the namespace rejects it."
    )
    status: ResolutionStatus = Field(
        description=(
            "`resolved`: one entity. `ambiguous`: several entities answer to the value; "
            "all are in `matches`. `unresolved`: nothing visible answers to it."
        )
    )
    reason: Optional[UnresolvedReason] = Field(
        default=None,
        description=(
            "Why a value is unresolved. A value whose only answers are hidden from the "
            "caller is `no_live_match`, exactly as one nobody claimed."
        ),
    )
    matches: list[IdentifierMatch]


class IdentifierResolveResponse(BaseModel):
    namespace: str = Field(description="The namespace as normalized.")
    entity_type: Optional[str] = None
    items: list[IdentifierResolveItem] = Field(
        description="One item per submitted value, in request order. Nothing is dropped."
    )


def _matches(
    candidates: list[IdentifierCandidate], rows_by_id: dict[uuid.UUID, dict[str, Any]]
) -> list[IdentifierMatch]:
    matches = []
    for candidate in candidates:
        row = rows_by_id.get(candidate.entity_id)
        if row is None:
            continue
        matches.append(
            IdentifierMatch(
                entity_id=candidate.entity_id,
                entity_type=row["entity_type"],
                canonical_name=row.get("canonical_name"),
                matched_via=candidate.matched_via,
                merged_member_ids=list(candidate.merged_member_ids),
            )
        )
    return matches


def _without_hidden_members(
    session: Session,
    candidates: dict[str, list[IdentifierCandidate]],
    project_id: uuid.UUID,
) -> dict[str, list[IdentifierCandidate]]:
    """Drop merged members the caller may not read, and the evidence they carried.

    Members are hidden by the merge itself, so entity visibility cannot judge
    them. A member row-level security withholds (or a public read may not
    embed) is not reported, and a match that rested only on such members is not
    an answer for this caller.
    """

    member_ids = {m for found in candidates.values() for c in found for m in c.merged_member_ids}
    if not member_ids:
        return candidates
    denied = hidden_ids(session, project_id, AssetKind.ENTITY, sorted(member_ids, key=str))
    if not denied:
        return candidates
    filtered: dict[str, list[IdentifierCandidate]] = {}
    for value, found in candidates.items():
        kept = []
        for candidate in found:
            members = tuple(m for m in candidate.merged_member_ids if m not in denied)
            if candidate.matched_via == "merged_member" and not members:
                continue
            kept.append(replace(candidate, merged_member_ids=members))
        filtered[value] = kept
    return filtered


@router.post("/identifiers/resolve", response_model=IdentifierResolveResponse)
def resolve_identifiers(
    request: Request,
    body: IdentifierResolveRequest,
    project_id: uuid.UUID = Query(...),
    user: AuthUser = Depends(get_current_user),
) -> IdentifierResolveResponse:
    """Find the entities that answer to source identifiers, following merges.

    When identity resolution merges entities, the survivor keeps one value per
    identifier property, but records elsewhere may still name a merged member
    by its old identifier. This reads the identifier claims (every identifier
    each entity ever carried, revoked claims excluded) and follows the active
    revision's merges on the caller's branch to the entity that is live now.

    Answers come from identifier claims only; a property value that was never
    recorded as a claim in the namespace does not resolve. Every submitted
    value is returned. An identifier that names several live entities is
    `ambiguous` and reports all of them. Entities the caller cannot read are
    omitted, so a hidden entity cannot be probed for: its identifier is reported
    `unresolved` like any other without a match.
    """

    try:
        namespace_name = normalize_namespace_name(body.namespace)
    except InvalidIdentityNamespaceError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    normalized = normalize_values(namespace_name, body.values)
    lookup = sorted({value for value in normalized if value is not None})
    with get_session() as session:
        verify_project_capability(session, project_id, user, "ontology.data.read")
        enforce_entity_content_read(session, project_id, user)
        tenant_id = project_tenant_id(session, project_id)
        try:
            candidates = resolve_identifier_values(
                session,
                project_id=project_id,
                tenant_id=tenant_id,
                namespace_name=namespace_name,
                normalized_values=lookup,
                entity_type=body.entity_type,
            )
        except TooManyClaimsError as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
        candidates = _without_hidden_members(session, candidates, project_id)
        entity_ids = list({c.entity_id: None for found in candidates.values() for c in found})
        rows = hydrate_entity_rows(
            session,
            project_id=project_id,
            tenant_id=tenant_id,
            entity_ids=entity_ids,
            view="summary",
            fields=(),
            include_avatars=False,
        )
        readable = {row["id"]: row for row in rows}
        items: list[IdentifierResolveItem] = []
        for value, normalized_value in zip(body.values, normalized, strict=True):
            matches = (
                _matches(candidates.get(normalized_value, []), readable)
                if normalized_value is not None
                else []
            )
            items.append(
                IdentifierResolveItem(
                    value=value,
                    normalized_value=normalized_value,
                    status=(
                        "unresolved"
                        if not matches
                        else "resolved"
                        if len(matches) == 1
                        else "ambiguous"
                    ),
                    reason=(
                        None
                        if matches
                        else "invalid_value"
                        if normalized_value is None
                        else "no_live_match"
                    ),
                    matches=matches,
                )
            )
        record_entity_content_disclosure(
            session,
            request,
            project_id,
            user,
            asset_type="ontology_entities",
            asset_id=project_id,
            details={
                "value_count": len(items),
                "resolved_count": sum(1 for item in items if item.matches),
            },
        )
        return IdentifierResolveResponse(
            namespace=namespace_name, entity_type=body.entity_type, items=items
        )


__all__ = ["router"]
