"""Retire unobserved source-defined claims after complete or affected replay."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

from sqlalchemy import ColumnElement, Select, update
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ontology.branch_visibility import owned_by_clause
from backend.core.ontology.branch_visibility_arms import main_owned_key_page
from backend.models.base import utcnow
from backend.models.knowledge.identity_resolution import EntityIdentifierClaim
from backend.models.tables.tabular_materialization_scratch import TabularMaterializationRunKey
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.identity_resolution.claims.write_locks import (
    acquire_identifier_claim_write_lock,
)
from backend.modules.ontology.tabular_mapping.identifiers.persistence import (
    KIND_IDENTIFIER_CLAIM_ID,
)
from backend.modules.ontology.tabular_mapping.materialization.affected_scope import AffectedRowScope
from backend.modules.ontology.tabular_mapping.materialization.progress import (
    ProgressCallback,
    report_progress,
)
from backend.modules.ontology.tabular_mapping.materialization.state import MaterializedRows


def revoke_unobserved_identifier_claims(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
    rows: MaterializedRows,
    affected_scope: AffectedRowScope | None = None,
    checkpoint: Callable[[], None] | None = None,
    page_size: int = 5_000,
    progress_callback: ProgressCallback | None = None,
) -> int:
    """Probe actual retained claim IDs without fetching claim payloads.

    The writer records inserted and unchanged matched IDs atomically with each
    row batch. Full runs examine their entire source scope; deltas narrow it to
    affected source identities. Orphaned contribution foreign keys are harmless.
    """
    if page_size <= 0:
        raise ValueError("page_size must be positive")
    if rows.failure_count:
        return 0
    claim = EntityIdentifierClaim
    owner = current_project_branch_id()
    scope: tuple[ColumnElement[bool], ...] = (
        col(claim.tenant_id) == mapping.tenant_id,
        col(claim.project_id) == mapping.project_id,
        col(claim.entity_type_name) == str(mapping.mapping_config["entity_type"]).strip().lower(),
        col(claim.source_asset_kind) == "datatable",
        col(claim.source_asset_id) == mapping.datatable_id,
        claim.metadata_json["mapping_id"].astext == str(mapping.id),
        claim.metadata_json["source"].astext.in_(
            ["tabular_mapping.identity_resolution", "tabular_mapping.identity_resolution.backfill"]
        ),
        col(claim.revoked_at).is_(None),
    )
    if affected_scope is not None:
        scope += (affected_scope.predicate(col(claim.source_locator)["row_key"].astext),)
    owned = owned_by_clause(claim, owner)
    after = None
    total = 0
    checked = 0
    while True:
        report_progress(progress_callback, "identifier_claim_cleanup", checked, None)
        if checkpoint is not None:
            checkpoint()
        acquire_identifier_claim_write_lock(
            session,
            tenant_id=mapping.tenant_id,
            project_id=mapping.project_id,
            project_branch_id=owner,
        )
        bounds = [*scope] if after is None else [*scope, col(claim.id) > after]
        page = list(session.scalars(_claim_id_page(owner, bounds, page_size)))
        if not page:
            return total
        unobserved = _unobserved(session, rows, page)
        if unobserved:
            now = utcnow()
            result = session.execute(
                update(claim)
                .where(*scope, owned, col(claim.id).in_(unobserved))
                .values(revoked_at=now, updated_at=now)
                .execution_options(synchronize_session=False)
            )
            total += max(0, int(getattr(result, "rowcount", 0) or 0))
        after = page[-1]
        checked += len(page)


def _claim_id_page(
    owner: uuid.UUID | None, conditions: list[ColumnElement[bool]], page_size: int
) -> Select[Any]:
    """The next ``page_size`` claim ids of ``owner`` matching ``conditions``, in id order.

    Main pages its base claims and each merged member's claims as separate
    ordered scans of ``ix_id_claims_active_tabular_mapping_cleanup``
    (``main_owned_key_page``); under the Main ``OR`` every page walked all of
    the mapping's Main claims to find the next ids.
    """

    claim = EntityIdentifierClaim
    if owner is None:
        page = main_owned_key_page(claim, claim.id, conditions, page_size)
    else:
        page = (
            select(col(claim.id))
            .where(*conditions, owned_by_clause(claim, owner))
            .order_by(col(claim.id))
            .limit(page_size)
        )
    return page.execution_options(include_all_project_branches=True)


def _unobserved(session: Session, rows: MaterializedRows, page: list[uuid.UUID]) -> list[uuid.UUID]:
    """The claims of ``page`` this run did not observe.

    The run's observed keys are probed by their full primary key. As a
    correlated anti-join inside the revoke, the planner sized the run's keys
    from statistics taken before the run wrote them and scanned every key of
    the run once per claim.
    """

    scratch = rows.scratch
    if scratch is None:
        return [claim_id for claim_id in page if claim_id not in rows.observed_identifier_claim_ids]
    key = TabularMaterializationRunKey
    observed = set(
        session.scalars(
            select(col(key.key)).where(
                col(key.run_id) == scratch.run_id,
                col(key.generation) == scratch.generation,
                col(key.kind) == KIND_IDENTIFIER_CLAIM_ID,
                col(key.key).in_([str(claim_id) for claim_id in page]),
            )
        )
    )
    return [claim_id for claim_id in page if str(claim_id) not in observed]
