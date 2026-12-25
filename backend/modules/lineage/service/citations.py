"""Citation lineage write helpers."""

from __future__ import annotations

import logging
import uuid
from dataclasses import replace
from typing import Any, Optional, cast

import sqlalchemy as sa
from sqlmodel import Session

from backend.models.assets.edges import AssetEdge, EmitterEnvelope
from backend.modules.asset_locators import validate_asset_locator
from backend.modules.assets import AssetKind, get_kind
from backend.modules.lineage.service.edges import record_edge
from backend.modules.lineage.service.types import CitationSource, UnknownCitationEdgeTypeError

logger = logging.getLogger(__name__)


def _filter_sources_by_project(
    session: Session,
    sources: list[CitationSource],
    *,
    expected_project_id: uuid.UUID,
) -> list[CitationSource]:
    """Drop sources whose asset doesn't belong to ``expected_project_id``.

    Resolves each ref via the asset registry so non-project-scoped
    kinds (e.g., ``CONVERSATION`` in tenants where it's not project-
    bound) pass through unchanged. Missing rows are dropped — an
    agent attesting against a non-existent UUID is the same shape of
    bug as attesting against a foreign project. Both are logged so
    drift gets noticed.

    Lookups are batched per AssetKind via a single
    ``SELECT id, project_id WHERE id IN (...)`` so an agent that
    attaches the cap (``MAX_ASSET_REFS``) of same-kind refs costs
    one round-trip per kind instead of N.
    """
    # Group refs by kind so each kind costs one SELECT regardless of
    # how many ids the agent attached.
    by_kind: dict[AssetKind, list[CitationSource]] = {}
    out: list[CitationSource] = []
    for source in sources:
        info = get_kind(source.kind)
        if not info.is_project_scoped:
            # Non-project-scoped kinds (e.g. CONVERSATION) pass
            # straight through — there's no project_id column to
            # check against.
            out.append(source)
            continue
        by_kind.setdefault(source.kind, []).append(source)

    for kind, kind_sources in by_kind.items():
        info = get_kind(kind)
        model = info.model_loader()
        ids = [s.id for s in kind_sources]
        model_table = cast(Any, model).__table__
        id_col = model_table.c.id
        project_col = model_table.c.project_id
        rows = session.execute(sa.select(id_col, project_col).where(id_col.in_(ids))).all()
        project_by_id: dict[uuid.UUID, Optional[uuid.UUID]] = {row[0]: row[1] for row in rows}
        for source in kind_sources:
            if source.id not in project_by_id:
                logger.warning(
                    "citation source %s(%s) not found; dropping",
                    source.kind.value,
                    source.id,
                )
                continue
            row_project = project_by_id[source.id]
            if row_project != expected_project_id:
                logger.warning(
                    "citation source %s(%s) belongs to project %s, expected %s; dropping",
                    source.kind.value,
                    source.id,
                    row_project,
                    expected_project_id,
                )
                continue
            out.append(source)
    return out


def record_citations(
    session: Session,
    *,
    target_kind: AssetKind,
    target_id: uuid.UUID,
    target_locator: Optional[dict[str, Any]] = None,
    sources: list[CitationSource],
    emitter: EmitterEnvelope,
    tenant_id: Optional[uuid.UUID] = None,
    expected_project_id: Optional[uuid.UUID] = None,
) -> list[AssetEdge]:
    """Bulk-emit citation edges for a fact-producing tool write.

    Implements the agent citation contract: every fact-producing
    tool that writes to an asset MUST declare the sources it
    consulted. ``record_citations`` materializes those declarations
    as ``cites``-family edges from each source back to the target,
    carrying both the source's locator (where in the source the
    fact came from) and the target's locator (where in the target
    the cited content was written).

    Each edge is SAVEPOINT-isolated so a failed citation write rolls
    back cleanly before propagating to the caller. A fact-producing
    tool write without its declared citation lineage is invalid.

    The ``target_locator`` ends up in ``edge_metadata['target_locator']``
    rather than the ``locator`` column. The locator column carries
    the *source* locator (where the fact came FROM); the target
    locator (where it landed) is drill-down metadata. This matches
    how downstream UIs render citations: the locator column points
    at the source span, and metadata fills in the target context.

    Returns the list of edges that were successfully recorded.

    Raises :class:`UnknownCitationEdgeTypeError` if any source
    requests an edge_type outside the citation-category subset of
    :mod:`backend.modules.lineage.registry`. Tenant-defined citation
    types are accepted as soon as an admin adds them — no code
    change needed.

    ``expected_project_id``: when supplied, every source is
    resolved against the asset registry and dropped if its
    ``project_id`` doesn't match. This is the defense against an
    agent that hallucinated (or maliciously fabricated) UUIDs of
    assets from other projects. Drops are logged but never raised —
    a cross-project ref is observability noise, not a write-blocker
    for the surrounding tool action. Callers that already verify
    project membership upstream (pipeline workers, e.g.) leave this
    None to skip the lookups.

    ``tenant_id`` may be ``None`` for supported legacy projects. Each
    citation still passes through :func:`record_edge`, which resolves both
    endpoint assets and requires them to belong to the same project and tenant
    before permitting a tenantless edge.
    """
    from backend.modules.lineage.registry import citation_edge_type_names

    allowed = citation_edge_type_names(session, tenant_id=tenant_id)
    for source in sources:
        if source.edge_type not in allowed:
            raise UnknownCitationEdgeTypeError(
                f"{source.edge_type!r} is not a citation edge type; allowed: {sorted(allowed)}"
            )

    target_locator = validate_asset_locator(
        target_kind,
        target_locator,
        role=f"{target_kind.value} target_locator",
    )

    normalized_sources: list[CitationSource] = []
    for source in sources:
        locator = validate_asset_locator(
            source.kind,
            source.locator,
            role=f"{source.kind.value} source locator",
        )
        normalized_sources.append(replace(source, locator=locator))
    sources = normalized_sources

    if expected_project_id is not None:
        sources = _filter_sources_by_project(
            session, sources, expected_project_id=expected_project_id
        )

    recorded: list[AssetEdge] = []
    for source in sources:
        with session.begin_nested():
            base_metadata: dict[str, Any] = {}
            if target_locator is not None:
                base_metadata["target_locator"] = target_locator
            edge = record_edge(
                session,
                upstream_kind=source.kind,
                upstream_id=source.id,
                downstream_kind=target_kind,
                downstream_id=target_id,
                edge_type=source.edge_type,
                edge_metadata=base_metadata or None,
                locator=source.locator,
                downstream_locator=target_locator,
                tenant_id=tenant_id,
                emitter=emitter,
            )
            recorded.append(edge)
    return recorded


__all__ = ["record_citations"]
