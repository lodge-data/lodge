"""Manual citation mutation routes."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.exc import IntegrityError

from backend.api.auth import get_current_user
from backend.api.citations.helpers import (
    _require_owned_user_citation,
    set_target_locator_metadata,
    validate_citation_locator,
)
from backend.api.citations.schemas import CitationCreate, CitationUpdate
from backend.api.deps import (
    ProjectPolicyOperation,
    get_or_404,
    get_session,
    parse_actor,
    verify_asset_capability,
    verify_project_access,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.api.files.access import require_citable_files
from backend.core.auth.base import AuthUser
from backend.core.authz.resolver import ProjectAuthz
from backend.models.assets.edges import EMITTER_KIND_USER_DIRECT, AssetEdgeRead, EmitterEnvelope
from backend.modules.assets import AssetKind, model_for
from backend.modules.lineage.registry import citation_edge_type_names
from backend.modules.lineage.service import (
    CitationSource,
    UnknownCitationEdgeTypeError,
    delete_edge,
    record_citations,
    update_edge,
)

router = APIRouter(prefix="/citations", tags=["lineage"])


def _require_citable_evidence(
    session,
    *,
    citing_kind: AssetKind,
    cited_kind: AssetKind,
    cited_id: uuid.UUID,
    user: AuthUser,
    authz: ProjectAuthz,
) -> None:
    """A file cited on an entity becomes readable by the entity's readers."""
    if citing_kind == AssetKind.ENTITY and cited_kind == AssetKind.FILE:
        require_citable_files(session, authz.project_id, [cited_id], user, authz)


@router.post(
    "",
    response_model=AssetEdgeRead,
    status_code=status.HTTP_201_CREATED,
)
def post_citation(
    payload: CitationCreate,
    user: AuthUser = Depends(get_current_user),
) -> AssetEdgeRead:
    if (
        payload.citing_asset.kind == payload.cited_asset.kind
        and payload.citing_asset.id == payload.cited_asset.id
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Self-citation is not allowed",
        )

    actor_id = parse_actor(user)

    with get_session() as session:
        citing_asset = get_or_404(
            session,
            model_for(payload.citing_asset.kind),
            payload.citing_asset.id,
            "Citing asset not found",
        )
        project = verify_project_access(session, citing_asset.project_id, user)
        verify_asset_capability(
            session,
            project_id=citing_asset.project_id,
            asset_kind=payload.citing_asset.kind,
            asset_id=payload.citing_asset.id,
            user=user,
            required_capability="asset.write.content",
            detail="Citing asset not found",
        )
        verify_project_irb_active(
            session,
            citing_asset.project_id,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        verify_project_export_controls(
            session,
            citing_asset.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )

        cited_asset = get_or_404(
            session,
            model_for(payload.cited_asset.kind),
            payload.cited_asset.id,
            "Cited asset not found",
        )
        if citing_asset.project_id != cited_asset.project_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cited asset must be in the same project as the citing asset",
            )
        cited_authz = verify_asset_capability(
            session,
            project_id=cited_asset.project_id,
            asset_kind=payload.cited_asset.kind,
            asset_id=payload.cited_asset.id,
            user=user,
            required_capability="asset.read.metadata",
            detail="Cited asset not found",
        )
        _require_citable_evidence(
            session,
            citing_kind=payload.citing_asset.kind,
            cited_kind=payload.cited_asset.kind,
            cited_id=payload.cited_asset.id,
            user=user,
            authz=cited_authz,
        )

        citing_locator = validate_citation_locator(
            session,
            kind=payload.citing_asset.kind,
            asset_id=payload.citing_asset.id,
            locator=payload.citing_locator,
            tenant_id=project.tenant_id,
            role="citing_locator",
        )
        cited_locator = validate_citation_locator(
            session,
            kind=payload.cited_asset.kind,
            asset_id=payload.cited_asset.id,
            locator=payload.cited_locator,
            tenant_id=project.tenant_id,
            role="cited_locator",
        )

        emitter = EmitterEnvelope(
            emitter_kind=EMITTER_KIND_USER_DIRECT,
            user_id=actor_id,
        )
        try:
            edges = record_citations(
                session,
                target_kind=payload.citing_asset.kind,
                target_id=payload.citing_asset.id,
                target_locator=citing_locator,
                sources=[
                    CitationSource(
                        kind=payload.cited_asset.kind,
                        id=payload.cited_asset.id,
                        locator=cited_locator,
                        edge_type=payload.edge_type,
                    )
                ],
                emitter=emitter,
                tenant_id=project.tenant_id,
                expected_project_id=citing_asset.project_id,
            )
        except UnknownCitationEdgeTypeError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(exc),
            ) from exc

        if not edges:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to record citation",
            )
        session.commit()
        return AssetEdgeRead.model_validate(edges[0])


@router.patch(
    "/{edge_id}",
    response_model=AssetEdgeRead,
    status_code=status.HTTP_200_OK,
)
def patch_citation(
    edge_id: uuid.UUID,
    payload: CitationUpdate,
    user: AuthUser = Depends(get_current_user),
) -> AssetEdgeRead:
    with get_session() as session:
        edge, project, _actor_id = _require_owned_user_citation(
            session=session,
            edge_id=edge_id,
            user=user,
        )

        next_edge_type = edge.edge_type
        if payload.edge_type is not None:
            allowed = citation_edge_type_names(session, tenant_id=project.tenant_id)
            if payload.edge_type not in allowed:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=(
                        f"{payload.edge_type!r} is not a citation edge type; "
                        f"allowed: {sorted(allowed)}"
                    ),
                )
            next_edge_type = payload.edge_type

        next_upstream_kind = AssetKind(edge.upstream_kind)
        next_upstream_id = edge.upstream_id
        if payload.cited_asset is not None:
            cited_asset = get_or_404(
                session,
                model_for(payload.cited_asset.kind),
                payload.cited_asset.id,
                "Cited asset not found",
            )
            if cited_asset.project_id != project.id:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Cited asset not found",
                )
            if (
                payload.cited_asset.kind.value == edge.downstream_kind
                and payload.cited_asset.id == edge.downstream_id
            ):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Self-citation is not allowed",
                )
            cited_authz = verify_asset_capability(
                session,
                project_id=project.id,
                asset_kind=payload.cited_asset.kind,
                asset_id=payload.cited_asset.id,
                user=user,
                required_capability="asset.read.metadata",
                detail="Cited asset not found",
            )
            _require_citable_evidence(
                session,
                citing_kind=AssetKind(edge.downstream_kind),
                cited_kind=payload.cited_asset.kind,
                cited_id=payload.cited_asset.id,
                user=user,
                authz=cited_authz,
            )
            next_upstream_kind = payload.cited_asset.kind
            next_upstream_id = payload.cited_asset.id

        next_locator = edge.locator
        if "cited_locator" in payload.model_fields_set:
            next_locator = validate_citation_locator(
                session,
                kind=next_upstream_kind,
                asset_id=next_upstream_id,
                locator=payload.cited_locator,
                tenant_id=project.tenant_id,
                role="cited_locator",
            )

        next_metadata = edge.edge_metadata
        if "citing_locator" in payload.model_fields_set:
            next_metadata = set_target_locator_metadata(
                next_metadata,
                validate_citation_locator(
                    session,
                    kind=AssetKind(edge.downstream_kind),
                    asset_id=edge.downstream_id,
                    locator=payload.citing_locator,
                    tenant_id=project.tenant_id,
                    role="citing_locator",
                ),
            )

        if next_metadata and "quote" in next_metadata and (
            next_upstream_kind != AssetKind(edge.upstream_kind)
            or next_upstream_id != edge.upstream_id
            or next_locator != edge.locator
        ):
            # A quote was verified at the old passage; it does not travel to a
            # corrected source or locator.
            next_metadata = {key: value for key, value in next_metadata.items() if key != "quote"}

        try:
            update_edge(
                session,
                edge,
                upstream_kind=next_upstream_kind,
                upstream_id=next_upstream_id,
                edge_type=next_edge_type,
                locator=next_locator,
                downstream_locator=edge.downstream_locator,
                edge_metadata=next_metadata,
            )
            session.commit()
        except IntegrityError as exc:
            session.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="A matching citation already exists",
            ) from exc
        session.refresh(edge)
        return AssetEdgeRead.model_validate(edge)


@router.delete(
    "/{edge_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_citation(
    edge_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> None:
    with get_session() as session:
        edge, _project, _actor_id = _require_owned_user_citation(
            session=session,
            edge_id=edge_id,
            user=user,
        )
        delete_edge(session, edge)
        session.commit()


__all__ = ["delete_citation", "patch_citation", "post_citation", "router"]
