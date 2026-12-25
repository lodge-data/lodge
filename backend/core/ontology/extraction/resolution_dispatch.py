"""Auto-dispatch the learned resolution engine after document extraction.

The single-pass extractor creates entities per document (it never merges -- that
is the learned engine's job). Once a document's entities are committed, this
dispatches the multi-lane-blocking + M3 + 3-band fixpoint engine
(``resolve_to_fixpoint``) per entity type the document touched, but only for types
that have a configured ``entity_resolution`` contract. Newly extracted entities
merge into the existing canonical graph, and relationships collapse for free as
their endpoints merge.

The fixpoint converges quickly when a document only added a handful of entities:
most passes merge nothing, so it terminates in one or two passes. Each pass still
re-blocks the entity type's full canonical set, so per-document dispatch is bounded
by the (small, incremental) pass count, not by re-resolving from scratch -- but the
per-pass work is project-wide-per-type, not document-local. Batched / region-scoped
resolution for bulk ingest (amortizing the per-pass scan across documents) is the
efficiency follow-up the fixpoint controller flags via ``complete=False``.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable

from sqlalchemy import text

logger = logging.getLogger(__name__)

_DOCUMENT_RESOLUTION_LOCK_SQL = text(
    "SELECT pg_advisory_xact_lock(hashtextextended(CAST(:lock_key AS text), 0))"
)


@dataclass
class EntityTypeResolution:
    """The outcome of resolving one entity type's canonical set to a fixpoint."""

    entity_type: str
    passes: int = 0
    converged: bool = False
    complete: bool = False
    auto_merge: int = 0
    review: int = 0
    cannot_link: int = 0
    run_ids: list[str] = field(default_factory=list)
    revision_ids: list[str] = field(default_factory=list)
    error: str | None = None

    @property
    def status(self) -> str:
        """Derived: a type resolved unless it recorded an error."""
        return "failed" if self.error else "completed"


@dataclass
class ResolutionDispatchSummary:
    """Per-document resolution dispatch outcome, surfaced on the projection run."""

    dispatched: list[EntityTypeResolution] = field(default_factory=list)
    skipped_no_contract: list[str] = field(default_factory=list)

    @property
    def any_failed(self) -> bool:
        return any(r.error for r in self.dispatched)

    def stage_status(self) -> str:
        """The projection-run stage status: skipped when nothing was dispatchable,
        partial when any type failed, completed otherwise."""
        if not self.dispatched:
            return "skipped"
        return "partial" if self.any_failed else "completed"

    def to_stage_details(self) -> dict[str, Any]:
        if not self.dispatched:
            return {
                "reason": "no entity_resolution contract configured for the touched types",
                "skipped_no_contract": self.skipped_no_contract,
            }
        return {
            "resolver_run_ids": [rid for r in self.dispatched for rid in r.run_ids],
            "graph_revision_ids": [rid for r in self.dispatched for rid in r.revision_ids],
            "by_entity_type": {
                r.entity_type: {
                    "status": r.status,
                    "passes": r.passes,
                    "converged": r.converged,
                    "complete": r.complete,
                    "auto_merge": r.auto_merge,
                    "review": r.review,
                    "cannot_link": r.cannot_link,
                    "run_ids": r.run_ids,
                    "revision_ids": r.revision_ids,
                    **({"error": r.error} if r.error else {}),
                }
                for r in self.dispatched
            },
            "skipped_no_contract": self.skipped_no_contract,
        }


def _lock_document_resolution(
    session: Any,
    *,
    project_id: uuid.UUID,
    contract_id: uuid.UUID,
) -> None:
    """Serialize inline document resolution for one project contract.

    Document extraction is intentionally parallel, while the resolution root is
    unique per project contract.  A transaction-scoped advisory lock makes each
    committed document wait its turn before opening that root instead of racing
    into the database uniqueness invariant.  The caller commits or rolls back
    after the type, which releases the lock on every path.
    """

    session.execute(
        _DOCUMENT_RESOLUTION_LOCK_SQL,
        {"lock_key": f"document-resolution:{project_id}:{contract_id}"},
    )


def dispatch_document_resolution(
    *,
    session_factory: Callable[[], Any],
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_types_touched: list[str],
    resolution_contracts: dict[str, Any],
    should_cancel: Callable[[], bool] | None = None,
) -> ResolutionDispatchSummary:
    """Run the learned fixpoint resolution per touched entity type that has a
    configured ``entity_resolution`` contract.

    ``resolution_contracts`` maps entity-type name to
    ``EffectiveEntityResolutionContract`` (from the compiled ontology contract).
    Types without a contract are recorded in ``skipped_no_contract`` and not
    resolved. A per-type resolution failure is captured (``status="failed"``) and
    does not abort the other types or the document: the extracted entities are
    already durable, so resolution is a best-effort downstream merge -- but the
    failure is logged and surfaced on the projection run, never swallowed.
    """

    from backend.modules.ontology.asset_contracts.types import (
        ENTITY_RESOLUTION_CONTRACT_WILDCARD,
    )
    from backend.modules.ontology.identity_resolution.fixpoint import resolve_to_fixpoint

    summary = ResolutionDispatchSummary()
    # Open-vocab document extraction is governed by the WILDCARD contract
    # ('*'): touched types are source-defined, so an exact-name-only lookup
    # would silently skip resolution for every real type.
    contract_by_type: dict[str, Any] = {}
    for entity_type in entity_types_touched:
        found = resolution_contracts.get(entity_type) or resolution_contracts.get(
            ENTITY_RESOLUTION_CONTRACT_WILDCARD
        )
        if found is not None:
            contract_by_type[entity_type] = found
    types_with_contract = list(contract_by_type)
    summary.skipped_no_contract = [
        t for t in entity_types_touched if t not in contract_by_type
    ]
    if not types_with_contract:
        return summary

    with session_factory() as session:
        for entity_type in types_with_contract:
            if should_cancel is not None and should_cancel():
                break
            contract = contract_by_type[entity_type]
            try:
                _lock_document_resolution(
                    session,
                    project_id=project_id,
                    contract_id=contract.contract_id,
                )
                result = resolve_to_fixpoint(
                    session,
                    tenant_id=tenant_id,
                    project_id=project_id,
                    contract_id=contract.contract_id,
                    entity_type_name=entity_type,
                )
                session.commit()
            except Exception as exc:  # noqa: BLE001 -- captured per-type + surfaced loudly
                session.rollback()
                logger.exception(
                    "resolution dispatch failed for entity_type=%s project_id=%s",
                    entity_type,
                    project_id,
                )
                summary.dispatched.append(
                    EntityTypeResolution(
                        entity_type=entity_type,
                        error=str(exc)[:500],
                    )
                )
                continue
            summary.dispatched.append(
                EntityTypeResolution(
                    entity_type=entity_type,
                    passes=result.pass_count,
                    converged=result.converged,
                    complete=result.complete,
                    auto_merge=result.total_auto_merges,
                    review=result.total_review,
                    cannot_link=result.total_cannot_link,
                    run_ids=[
                        str(p.run_id) for p in result.passes if p.run_id is not None
                    ],
                    revision_ids=[
                        str(p.revision_id) for p in result.passes if p.revision_id is not None
                    ],
                )
            )
    return summary


__all__ = [
    "EntityTypeResolution",
    "ResolutionDispatchSummary",
    "dispatch_document_resolution",
]
