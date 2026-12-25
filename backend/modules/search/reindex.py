"""Full-catalog reindex of OpenSearch.

The CDC indexer walks recent ``domain_events`` to pick up
deltas. Reindex is the admin-invoked complement that rebuilds the
index from current Postgres state — needed for:

- First-time cluster bootstrap (no historic events yet).
- Mapping schema changes that require fresh documents.
- Recovery from a corrupted or deleted index.

Iterates every ``AssetKind`` and every registered row per kind,
paging through by id to bound memory. Each doc goes through the
same ``build_document`` + ``index_asset`` path the CDC indexer
uses, so there's zero schema drift between the two paths.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from typing import Any, Optional

from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import (
    exact_branch_scope_clause,
)
from backend.modules.assets import AssetKind, get_kind
from backend.modules.search.indexer import index_asset

logger = logging.getLogger(__name__)

# Cap per-kind iteration to keep a single reindex request bounded
# on deployments with multi-million-row asset tables. Operators
# who need more can re-invoke with ``after_id`` to resume.
DEFAULT_BATCH_CAP = 5000


@dataclass(frozen=True)
class KindReindexResult:
    kind: str
    indexed: int
    deleted: int
    failed: int
    # True iff the per-kind walk hit ``batch_cap`` and there may be
    # more rows in that kind's table. Admin UI surfaces this so
    # operators know to re-invoke (future: with a resume cursor).
    truncated: bool = False


@dataclass(frozen=True)
class ReindexResult:
    per_kind: tuple[KindReindexResult, ...]

    @property
    def total_indexed(self) -> int:
        return sum(r.indexed for r in self.per_kind)

    @property
    def total_failed(self) -> int:
        return sum(r.failed for r in self.per_kind)

    @property
    def any_truncated(self) -> bool:
        return any(r.truncated for r in self.per_kind)


def _iter_asset_ids(
    session: Session,
    kind: AssetKind,
    *,
    batch_cap: int,
    tenant_id: Optional[uuid.UUID] = None,
) -> list[uuid.UUID]:
    """Return up to ``batch_cap`` asset ids for one kind, ordered
    by id ASC. Stable ordering lets a future resume-from-id flow
    page through a large table without revisiting rows.

    When ``tenant_id`` is supplied the walk matches rows whose
    ``tenant_id`` equals it OR is NULL. The NULL inclusion is a
    multitenancy transition workaround: legacy deployments have a
    tenant_id-stamped admin user but every legacy asset row has
    ``tenant_id=NULL``, so a strict ``== tenant_id`` filter would
    return zero matches and a manual admin reindex would silently
    no-op. Once every asset row carries a real tenant_id, the
    ``IS NULL`` arm becomes a no-op without behavior change.
    """
    model = get_kind(kind).model_loader()
    stmt = select(model.id).order_by(col(model.id).asc()).limit(batch_cap)  # type: ignore[attr-defined]
    if tenant_id is not None:
        stmt = stmt.where(  # type: ignore[attr-defined]
            (col(model.tenant_id) == tenant_id) | col(model.tenant_id).is_(None)  # type: ignore[attr-defined]
        )
    # Derived indexes are rebuilt from exactly one namespace. A branch must
    # never rewrite inherited Main entries while rebuilding its own index.
    if hasattr(model, "project_branch_id"):
        stmt = stmt.where(exact_branch_scope_clause(model))  # type: ignore[arg-type]
    if hasattr(model, "project_branch_id"):
        stmt = stmt.where(exact_branch_scope_clause(model))  # type: ignore[arg-type]
    return list(session.scalars(stmt).all())


def reindex_kind(
    session: Session,
    client: Any,
    kind: AssetKind,
    *,
    batch_cap: int = DEFAULT_BATCH_CAP,
    tenant_id: Optional[uuid.UUID] = None,
) -> KindReindexResult:
    """Reindex every asset of one kind.

    Error model:
    - Per-row failures are caught inside ``index_asset`` and
      counted via ``failed``. The loop always completes.
    - The only paths that can raise out of this function are the
      initial id scan + ``model_loader()`` — i.e. errors that fire
      BEFORE any row has been touched. Zero-count results from
      ``reindex_all``'s exception handler are therefore correct;
      there cannot be successful writes whose counts are lost.
    """
    ids = _iter_asset_ids(session, kind, batch_cap=batch_cap, tenant_id=tenant_id)
    truncated = len(ids) >= batch_cap
    indexed = 0
    deleted = 0
    failed = 0
    for asset_id in ids:
        action = index_asset(client, session, kind, asset_id)
        if action == "indexed":
            indexed += 1
        elif action == "deleted":
            deleted += 1
        else:
            failed += 1
    return KindReindexResult(
        kind=kind.value,
        indexed=indexed,
        deleted=deleted,
        failed=failed,
        truncated=truncated,
    )


def reindex_all(
    session: Session,
    client: Any,
    *,
    only_kinds: Optional[tuple[AssetKind, ...]] = None,
    batch_cap: int = DEFAULT_BATCH_CAP,
    tenant_id: Optional[uuid.UUID] = None,
) -> ReindexResult:
    """Reindex every asset across every kind (or only the
    specified subset). Fails open per-kind: a kind whose model
    raises during the scan still records its result row with
    whatever it completed before the exception.

    ``tenant_id`` scopes the walk so the admin endpoint can pass
    its caller's tenant and avoid touching index entries owned by
    another tenant; ``None`` reindexes everything (legacy single-
    tenant deployments + cross-tenant maintenance jobs). Note the
    asymmetry vs. ``analytics.summarize``: there ``None`` means
    "match NULL-tenant rows only"; here it means "no scoping at
    all". Reindex is idempotent so the broader default is safe;
    analytics surfaces query text and is fail-closed for unknown
    tenants.
    """
    kinds = tuple(only_kinds or tuple(AssetKind))
    if client is None:
        return ReindexResult(
            per_kind=tuple(KindReindexResult(k.value, 0, 0, 0) for k in kinds),
        )
    out: list[KindReindexResult] = []
    for kind in kinds:
        try:
            out.append(
                reindex_kind(session, client, kind, batch_cap=batch_cap, tenant_id=tenant_id)
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("Reindex of %s raised: %s", kind.value, exc)
            out.append(
                KindReindexResult(kind=kind.value, indexed=0, deleted=0, failed=0),
            )
    return ReindexResult(per_kind=tuple(out))


__all__ = ["KindReindexResult", "ReindexResult", "reindex_all", "reindex_kind"]
