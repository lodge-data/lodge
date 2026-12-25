"""Revision-fenced proof that narrowing a broad summary preserves source semantics."""

from __future__ import annotations

import json
import logging
from typing import Any, Callable, cast

import redis
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlmodel import Session

from backend.config import settings
from backend.core.db.statement_budget import StatementBudgetExceeded, statement_budget
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.project_branches.namespace import branch_mutable_key
from backend.modules.ontology.active_revision_access import active_entity_graph_revision_id
from backend.modules.ontology.timeseries.cohort import MAX_COHORT_SOURCES, CohortSource
from backend.modules.ontology.timeseries.summary_cache_storage import SERVING_TTL_SECONDS
from backend.modules.ontology.timeseries.summary_descriptor import cache_context_for_descriptor
from backend.modules.ontology.timeseries.summary_result_cache import SummaryCacheContext

logger = logging.getLogger(__name__)
_REQUEST_TTL_SECONDS = 65 * 60


def _key(context: SummaryCacheContext, part: str) -> str:
    return branch_mutable_key(context.prefix, "subset-source-proof", part)


def proof_requested(client: redis.Redis, context: SummaryCacheContext) -> bool:
    try:
        return bool(client.exists(_key(context, "requested")))
    except redis.RedisError:
        return False


def request_proof(client: redis.Redis, context: SummaryCacheContext, shape_id: str) -> None:
    """Request one background proof for an already registered broad shape."""
    from backend.modules.ontology.timeseries.summary_projection import (
        _descriptor_key,
        queue_summary_shape_refresh,
    )

    try:
        client.set(_key(context, "requested"), "1", ex=_REQUEST_TTL_SECONDS)
        raw = cast(bytes | None, client.get(_descriptor_key(shape_id)))
        descriptor = json.loads(raw) if raw is not None else None
        if not isinstance(descriptor, dict) or descriptor.get("_shape_id") != shape_id:
            client.delete(_key(context, "requested"))
            return
        if not queue_summary_shape_refresh(descriptor):
            # A job may already be queued. Its worker will see this request.
            return
    except (redis.RedisError, TypeError, ValueError):
        logger.warning("Could not request summary source proof", exc_info=True)


def source_uniqueness(client: redis.Redis, context: SummaryCacheContext) -> bool | None:
    """A missing, negative or unreadable proof never authorizes reuse."""
    try:
        value = client.get(_key(context, "result"))
        if value in (b"unique", "unique"):
            return True
        if value in (b"overlap", "overlap"):
            return False
        return None
    except redis.RedisError:
        logger.warning("Could not read summary source proof", exc_info=True)
        return None


def record_proof(
    client: redis.Redis, context: SummaryCacheContext, sources: list[CohortSource]
) -> None:
    """Record one result under the exact source and access revision."""
    owners = [source.owner_id for source in sources]
    try:
        client.set(
            _key(context, "result"),
            "unique" if len(owners) == len(set(owners)) else "overlap",
            ex=SERVING_TTL_SECONDS,
        )
    except redis.RedisError:
        logger.warning("Could not store summary source proof", exc_info=True)


def discover_all_sources(
    session: Session,
    parsed: dict[str, Any],
    discover: Callable[..., list[CohortSource]],
) -> list[CohortSource]:
    """Read every source in bounded pages, retaining existing worker limits."""
    sources_by_ref: dict[Any, CohortSource] = {}
    source_id_after = None
    while True:
        sources = discover(
            session,
            project_id=parsed["project_id"],
            tenant_id=parsed["tenant_id"],
            request=parsed["request"],
            property_names=parsed["property_names"],
            group_filters=parsed["group_filters"],
            source_id_after=source_id_after,
            source_limit=MAX_COHORT_SOURCES,
        )
        sources_by_ref.update({source.source_ref_id: source for source in sources})
        if len(sources_by_ref) > settings.ontology_summary_projection_max_sources:
            raise ValueError(
                "Summary projection source coverage exceeds the configured "
                f"worker bound of {settings.ontology_summary_projection_max_sources}."
            )
        if len(sources) < MAX_COHORT_SOURCES:
            return list(sources_by_ref.values())
        next_source_id = max(source.source_ref_id for source in sources)
        if next_source_id == source_id_after:
            raise RuntimeError("Cohort source pagination did not advance.")
        source_id_after = next_source_id


def anchor_owners_unique(session: Session, parsed: dict[str, Any]) -> bool:
    """Prove uniqueness over a superset of every source the shape can discover.

    The discovery query joins an anchor definition by mapping. Here we include
    every project source whose mapping has that definition, even in inactive
    mappings or other branches. Those extra sources can only deny reuse. Branch
    copy-on-write changes canonical owners, so branches retain the fallback.
    """
    if current_project_branch_id() is not None:
        return False
    revision_id = active_entity_graph_revision_id(session, project_id=parsed["project_id"])
    total, owners = session.execute(
        text(
            """
            SELECT count(*), count(DISTINCT coalesce(member.canonical_entity_id, source.entity_id))
            FROM entity_timeseries_source_refs source
            LEFT JOIN entity_graph_effective_memberships member
              ON member.revision_id = :revision_id AND member.member_entity_id = source.entity_id
            WHERE source.project_id = :project_id
              AND source.tenant_id IS NOT DISTINCT FROM CAST(:tenant_id AS uuid)
              AND EXISTS (
                SELECT 1 FROM entity_timeseries_property_definitions definition
                WHERE definition.mapping_id = source.mapping_id
                  AND definition.property_name = :anchor
              )
            """
        ),
        {
            "revision_id": revision_id,
            "project_id": parsed["project_id"],
            "tenant_id": parsed["tenant_id"],
            "anchor": parsed["request"].anchor_property,
        },
    ).one()
    return total == owners


def ensure_requested_proof(
    session: Session,
    client: redis.Redis,
    context: SummaryCacheContext,
    parsed: dict[str, Any],
    context_factory: Callable[..., SummaryCacheContext | None],
) -> None:
    """Backfill a proof only when a narrower read has requested one."""
    if not context.open_inputs or parsed["request"].projection is not None:
        return
    try:
        requested = client.get(_key(context, "requested"))
        complete = client.get(_key(context, "result"))
    except redis.RedisError:
        logger.warning("Could not check summary source proof request", exc_info=True)
        return
    if not requested or complete:
        return
    try:
        with statement_budget(statement_ms=3000, total_seconds=5):
            unique = anchor_owners_unique(session, parsed)
            checked = cache_context_for_descriptor(session, parsed, context_factory)
    except (SQLAlchemyError, StatementBudgetExceeded):
        session.rollback()
        logger.warning("Could not verify summary source ownership", exc_info=True)
        return
    if checked is not None and checked.revision == context.revision:
        try:
            client.set(
                _key(context, "result"), "unique" if unique else "overlap", ex=SERVING_TTL_SECONDS
            )
        except redis.RedisError:
            logger.warning("Could not store summary source proof", exc_info=True)
