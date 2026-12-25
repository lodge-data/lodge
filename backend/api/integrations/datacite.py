"""DataCite DOI minting endpoint.

Route:

- ``POST /publications/{publication_id}/doi`` — mint a real DOI for
  the publication. Gated by :func:`verify_project_access`; writes
  the returned DOI onto ``citation_metadata.doi`` and emits a
  ``publication.doi.minted`` DomainEvent so the activity feed
  picks it up.

The DataCite client is injected via FastAPI dependency
(:func:`get_datacite_client`) so tests can pass a fake without
hitting the network. Production wires the httpx-backed impl built
from :func:`build_client_from_settings`.
"""

from __future__ import annotations

import logging
import uuid

from fastapi import APIRouter, Depends, HTTPException, status

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_or_404,
    get_session,
    parse_actor,
    verify_project_access,
    verify_project_capability,
    verify_project_export_controls,
)
from backend.config import settings
from backend.core.auth.base import AuthUser
from backend.core.publishing.service import resolve_source_kind
from backend.models.publishing import PublishedDataset
from backend.modules.assets import AssetKind
from backend.modules.events.bus import build_domain_event, publish_and_persist
from backend.modules.publishing.datacite import (
    DataCiteClient,
    DataCiteError,
    DataCiteNetworkError,
    DataCiteNotConfiguredError,
    DataCiteResponseError,
    build_client_from_settings,
    mint_doi,
)

logger = logging.getLogger(__name__)

router = APIRouter(tags=["publications"])


def get_datacite_client() -> DataCiteClient:
    """FastAPI dependency that resolves the DataCite client.

    Tests override this with ``app.dependency_overrides`` to
    inject a fake. When the real path raises
    :class:`DataCiteNotConfiguredError` (creds missing), translate
    here — the endpoint body can't see dep-stage exceptions, so
    catching downstream wouldn't produce a 503. Generic message
    so env-var names don't leak through the API.
    """
    try:
        return build_client_from_settings(settings)
    except DataCiteNotConfiguredError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="DataCite integration is not available",
        ) from exc


@router.post("/publications/{publication_id}/doi")
def mint_publication_doi(
    publication_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
    client: DataCiteClient = Depends(get_datacite_client),
) -> dict:
    """Mint a DataCite DOI for the publication.

    Returns ``{"doi": "<registered_doi>"}`` on success. Maps
    error paths to HTTP statuses:

    - publication missing / cross-project → 404
    - DataCite not configured → 503 (generic — doesn't leak which
      env var is blank)
    - DataCite 4xx (bad payload) → 400 with the error detail
    - DataCite 5xx / network → 502
    - Publication already has a DOI → 409
    """
    with get_session() as session:
        pub = get_or_404(session, PublishedDataset, publication_id, detail="Publication not found")
        verify_project_access(session, pub.project_id, user, capability="asset.read.content")
        verify_project_capability(session, pub.project_id, user, "publication.create")
        source_kind = resolve_source_kind(session, pub.source_type, pub.source_id)
        verify_project_export_controls(
            session,
            pub.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_PUBLIC_RELEASE,
            asset_kind=source_kind.value if source_kind is not None else None,
            asset_id=pub.source_id,
        )
        landing_url = settings.datacite_landing_url_template.format(
            publication_id=str(publication_id)
        )
        try:
            doi = mint_doi(
                session,
                publication_id,
                client=client,
                landing_url=landing_url,
                prefix=settings.datacite_prefix,
                publisher_default=settings.datacite_publisher_default,
            )
        except DataCiteNotConfiguredError as exc:
            # 503: feature not configured. Generic message —
            # build_client_from_settings logs the specific
            # missing keys for operators.
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="DataCite integration is not available",
            ) from exc
        except DataCiteResponseError as exc:
            # 4xx from DataCite = caller's payload was rejected
            # (bad metadata). 5xx = their side; retry.
            upstream = exc.status_code
            # Log the full error body for operators — contains the
            # precise DataCite diagnostic. Don't forward it to the
            # API caller: the shared-repository model means one
            # project's error could reveal details about another's
            # DOI state in the same repository.
            logger.warning(
                "DataCite rejected mint for publication %s: status=%s errors=%s",
                publication_id,
                upstream,
                exc.errors,
            )
            if 400 <= upstream < 500:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=(
                        "DataCite rejected the citation metadata. "
                        "Check title, creators, publisher, publication_year, "
                        "and landing URL, then retry."
                    ),
                ) from exc
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="DataCite upstream error",
            ) from exc
        except DataCiteNetworkError as exc:
            # DNS / TLS / timeout / connection refused. Retryable
            # upstream failure — 502 tells automated retriers to
            # try again, unlike 400 which signals permanent.
            logger.warning("DataCite network error for publication %s: %s", publication_id, exc)
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="DataCite is unreachable — try again later.",
            ) from exc
        except DataCiteError as exc:
            # Local-validation failures (no credentials, missing
            # citation fields, already-minted DOI). Message is
            # caller-actionable so the UI surfaces it directly.
            message = str(exc)
            already_minted = "already has a DOI" in message
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT
                if already_minted
                else status.HTTP_400_BAD_REQUEST,
                detail=message,
            ) from exc

        actor_id = parse_actor(user)
        publish_and_persist(
            session,
            build_domain_event(
                verb="publication.doi.minted",
                project_id=pub.project_id,
                actor_id=actor_id,
                asset_kind=AssetKind.PUBLISHED_DATASET.value,
                asset_id=publication_id,
                payload={"publication_id": str(publication_id), "doi": doi},
            ),
        )
        session.commit()
        return {"doi": doi}


__all__ = ["get_datacite_client", "router"]
