"""``tabular_agent_entities`` - row-agent ontology extraction for DataTables."""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Mapping
from copy import deepcopy
from typing import Any, Awaitable, Callable, Optional, TypeVar

from backend.core.tables.storage.tiered_read import TieredReadError, read_rows
from backend.models.tables.data_tables import DataTable
from backend.modules.asset_graph import DynamicPartitionsSpec, asset
from backend.modules.asset_graph.assets.tabular_agent_entities_cleanup import (
    cleanup_stale_row_agent_contributions as _cleanup_stale_row_agent_contributions,
)
from backend.modules.asset_graph.assets.tabular_agent_entities_cleanup import (
    empty_cleanup as _empty_cleanup,
)
from backend.modules.asset_graph.assets.tabular_agent_entities_cleanup import (
    has_active_row_agent_contributions as _has_active_row_agent_contributions,
)
from backend.modules.asset_graph.assets.tabular_agent_entities_cleanup import (
    is_stale_projection_run as _is_stale_projection_run,
)
from backend.modules.asset_graph.assets.tabular_agent_entities_cleanup import (
    mark_stale_projection_run as _mark_stale_projection_run,
)
from backend.modules.asset_graph.assets.tabular_agent_entities_cleanup import (
    row_agent_projection_skip_reason as _row_agent_projection_skip_reason,
)
from backend.modules.asset_graph.assets.tabular_agent_entities_control import RowAgentExecution
from backend.modules.asset_graph.assets.tabular_agent_entities_projection import (
    complete_row_agent_projection_run as _complete_projection_run,
)
from backend.modules.asset_graph.assets.tabular_agent_entities_projection import (
    fail_row_agent_projection_run as _fail_projection_run,
)
from backend.modules.asset_graph.assets.tabular_agent_entities_projection import (
    latest_source_materialization as _latest_source_materialization,
)
from backend.modules.asset_graph.assets.tabular_agent_entities_projection import (
    row_agent_request_proof,
)
from backend.modules.asset_graph.assets.tabular_agent_entities_projection import (
    start_row_agent_projection_run as _start_projection_run,
)
from backend.modules.asset_graph.assets.tabular_agent_entities_rows import (
    agent_columns as _agent_columns,
)
from backend.modules.asset_graph.assets.tabular_agent_entities_rows import (
    is_internal_column as _is_internal_column,
)
from backend.modules.asset_graph.assets.tabular_agent_entities_rows import (
    json_safe as _json_safe,
)
from backend.modules.asset_graph.assets.tabular_agent_entities_rows import (
    row_identity as _row_identity,
)
from backend.modules.asset_graph.assets.tabular_agent_entities_rows import (
    rows_for_agent as _rows_for_agent,
)
from backend.modules.asset_graph.assets.tabular_agent_entities_rows import (
    stable_row_key as _stable_row_key,
)
from backend.modules.asset_graph.assets.tabular_agent_entities_rows import (
    stringify_value as _stringify_value,
)
from backend.modules.asset_graph.runtime.runner import RunContext
from backend.modules.assets import AssetKind
from backend.modules.ontology.asset_contracts.service import compile_ontology_contract

logger = logging.getLogger(__name__)

T = TypeVar("T")

__all__ = [
    "TABULAR_AGENT_ENTITIES_PARTITION_SPEC",
    "TabularAgentEntitiesError",
    "materialize_tabular_agent_entities",
    "register_tabular_agent_entities_asset",
    "_agent_columns",
    "_cleanup_stale_row_agent_contributions",
    "_has_active_row_agent_contributions",
    "_is_internal_column",
    "_is_stale_projection_run",
    "_json_safe",
    "_latest_source_materialization",
    "_mark_stale_projection_run",
    "_row_identity",
    "_rows_for_agent",
    "_stable_row_key",
    "_stringify_value",
]


class TabularAgentEntitiesError(Exception):
    """Raised when row-agent table extraction cannot proceed."""


TABULAR_AGENT_ENTITIES_PARTITION_SPEC = DynamicPartitionsSpec(name="tabular_agent_datatables")

_resolve_fn: Optional[Callable[..., Awaitable[dict[str, Any]]]] = None
_session_factory_override: Optional[Callable[[], Any]] = None


def _get_loop() -> asyncio.AbstractEventLoop:
    from backend.workers.runtime import get_loop

    return get_loop()


def _run_sync(coro: Awaitable[T]) -> T:
    return _get_loop().run_until_complete(coro)


def _total_int(totals: Mapping[str, Any], key: str) -> int:
    try:
        return int(totals.get(key) or 0)
    except (TypeError, ValueError):
        return 0


def _total_list(totals: Mapping[str, Any], key: str) -> list[Any]:
    value = totals.get(key)
    if isinstance(value, list):
        return value
    if isinstance(value, tuple):
        return list(value)
    return []


def _get_session_factory() -> Callable[[], Any]:
    if _session_factory_override is not None:
        return _session_factory_override
    from backend.workers.ingest import _get_session

    return _get_session


def _entity_vector_store(dimension: int):
    from backend.core.ontology.agents.semantic import ENTITY_COLLECTION
    from backend.workers.runtime import get_vector_collection

    return get_vector_collection(ENTITY_COLLECTION, dimension)


async def _default_resolve(
    *,
    project_id: uuid.UUID,
    datatable_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    rows: list[dict[str, Any]],
    session_factory: Callable[[], Any],
    execution: RowAgentExecution | None = None,
    resume_context: str | None = None,
    parent_projection_run_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    from backend.core.embeddings.factory import build_embedding_provider
    from backend.core.llm.client import make_async_chat_client
    from backend.core.llm.dispatch import get_active_agent, get_active_embedder
    from backend.core.ontology.tabular.agent import resolve_tabular_rows
    from backend.modules.asset_graph.assets.entities import _validate_llm_base_url

    with session_factory() as session:
        agent_cfg = get_active_agent(session)
        embed_cfg = get_active_embedder(session)
    if agent_cfg is None or embed_cfg is None:
        raise TabularAgentEntitiesError(
            "No active agent or embedder configured for tabular row ontology extraction."
        )

    _validate_llm_base_url(agent_cfg.base_url)
    embedder = build_embedding_provider(embed_cfg)
    vectors = _entity_vector_store(embedder.dimension())
    client = make_async_chat_client(agent_cfg)
    return await resolve_tabular_rows(
        client=client,
        model=agent_cfg.model,
        embedder=embedder,
        vectors=vectors,
        session_factory=session_factory,
        project_id=project_id,
        datatable_id=datatable_id,
        tenant_id=tenant_id,
        rows=rows,
        base_url=agent_cfg.base_url,
        provider=agent_cfg.provider,
        client_type=agent_cfg.client_type,
        supports_reasoning=agent_cfg.supports_reasoning,
        execution=execution,
        resume_context=resume_context,
        parent_projection_run_id=parent_projection_run_id,
    )


def materialize_tabular_agent_entities(*, context: RunContext) -> dict[str, Any]:
    datatable_id = _parse_partition_key(context.partition_key)
    session = context.session
    datatable = session.get(DataTable, datatable_id)
    if datatable is None:
        logger.info(
            "tabular_agent_entities skipped: datatable_id=%s no longer exists",
            datatable_id,
        )
        return _skipped_result(datatable_id, "DataTable no longer exists.")
    if getattr(datatable, "archived_at", None) is not None:
        logger.info("tabular_agent_entities skipped: datatable_id=%s is archived", datatable_id)
        return _skipped_result(datatable_id, "DataTable is archived.")
    if datatable.project_id is None:
        raise TabularAgentEntitiesError(
            f"DataTable {datatable_id} has no project_id; cannot extract ontology entities."
        )

    from backend.core.ontology.branch_preflight import preflight_branch_writes

    preflight_branch_writes(
        operation="Tabular row-agent extraction",
        writes=("pipeline_runs",),
        remedy="Row-agent resolver checkpoints currently require Main.",
    )

    contract = compile_ontology_contract(
        session,
        project_id=datatable.project_id,
        source_asset_kind=AssetKind.DATATABLE,
        source_asset_id=datatable.id,
        target_asset_key="tabular_ontology",
    )
    # Preserve the source even if stale-run reconciliation commits below.
    source_table = DataTable.model_validate(deepcopy(datatable.model_dump()))
    request_proof = row_agent_request_proof(session, source_table, contract)
    if request_proof["projection_policy_mode"] == "disabled":
        return _skipped_result(datatable_id, "Row-agent ontology projection is disabled.")
    skip_reason = _row_agent_projection_skip_reason(
        session, source_table, request_fingerprint=request_proof["row_agent_request_fingerprint"]
    )
    if skip_reason:
        return _skipped_result(datatable_id, skip_reason)

    execution = RowAgentExecution.capture(context, datatable, _get_session_factory())

    projection_run = _start_projection_run(
        session,
        context=context,
        datatable=source_table,
        contract=contract,
        execution_metadata=execution.metadata() if execution else None,
        request_proof=request_proof,
    )
    session.commit()
    cleanup: dict[str, int] = _empty_cleanup()
    try:
        if execution:
            execution.check()
        rows_result = read_rows(
            session, source_table, limit=None, transaction_id=source_table.live_transaction_id
        )
        row_chunks = _rows_for_agent(source_table, rows_result.rows)
        if execution:
            execution.check()
        if not row_chunks:
            cleanup = _complete_empty_projection(
                session,
                datatable=datatable,
                projection_run=projection_run,
                contract=contract,
                execution=execution,
            )
            return _result(
                datatable_id,
                created=0,
                merged=0,
                reused=0,
                failed_batches=[],
                cleanup=cleanup,
                needs_review=0,
                entity_ids=[],
                projection_run_id=str(projection_run.id),
            )

        totals = _run_resolver(
            source_table,
            row_chunks,
            execution=execution,
            resume_context=request_proof["row_agent_request_fingerprint"],
            parent_projection_run_id=projection_run.id,
        )
        active_contribution_keys = {
            str(key) for key in _total_list(totals, "contribution_keys") if key
        }
        if execution:
            execution.check()
        if not _total_list(totals, "failed_batches"):
            cleanup = _cleanup_stale_row_agent_contributions(
                session,
                datatable,
                active_contribution_keys=active_contribution_keys,
                check_cancelled=execution.check if execution else None,
            )
            if execution:
                execution.guard(session, lock=True)
            session.commit()
        _complete_projection_run(
            session,
            projection_run=projection_run,
            contract=contract,
            row_count=len(row_chunks),
            totals=totals,
            cleanup=cleanup,
            execution=execution,
        )
        if execution:
            execution.guard(session, lock=True)
        return _result(
            datatable_id,
            created=_total_int(totals, "created"),
            merged=_total_int(totals, "merged"),
            reused=_total_int(totals, "reused"),
            failed_batches=_total_list(totals, "failed_batches"),
            cleanup=cleanup,
            run_id=str(totals.get("run_id") or ""),
            needs_review=_total_int(totals, "needs_review"),
            entity_ids=_total_list(totals, "entity_ids"),
            projection_run_id=str(projection_run.id),
        )
    except TieredReadError as exc:
        _fail_projection_run(session, projection_run, str(exc), cleanup=cleanup)
        raise TabularAgentEntitiesError(str(exc)) from exc
    except Exception as exc:
        session.rollback()
        _fail_projection_run(session, projection_run, str(exc), cleanup=cleanup)
        raise


def _parse_partition_key(partition_key: str | None) -> uuid.UUID:
    if not partition_key:
        raise TabularAgentEntitiesError(
            "tabular_agent_entities requires a partition_key (DataTable UUID)."
        )
    try:
        return uuid.UUID(partition_key)
    except (TypeError, ValueError) as exc:
        raise TabularAgentEntitiesError(
            f"tabular_agent_entities partition_key {partition_key!r} is not a UUID."
        ) from exc


def _skipped_result(datatable_id: uuid.UUID, reason: str) -> dict[str, Any]:
    return _result(
        datatable_id,
        created=0,
        merged=0,
        reused=0,
        failed_batches=[],
        cleanup=_empty_cleanup(),
        needs_review=0,
        entity_ids=[],
        skipped_reason=reason,
    )


def _complete_empty_projection(
    session,
    *,
    datatable: DataTable,
    projection_run,
    contract,
    execution: RowAgentExecution | None = None,
) -> dict[str, int]:
    cleanup = _cleanup_stale_row_agent_contributions(
        session,
        datatable,
        active_contribution_keys=set(),
        check_cancelled=execution.check if execution else None,
    )
    if execution:
        execution.guard(session, lock=True)
    session.commit()
    _complete_projection_run(
        session,
        projection_run=projection_run,
        contract=contract,
        row_count=0,
        totals={
            "created": 0,
            "merged": 0,
            "reused": 0,
            "needs_review": 0,
            "failed_batches": [],
            "entity_ids": [],
            "contribution_keys": [],
            "run_id": "",
        },
        cleanup=cleanup,
        execution=execution,
    )
    if execution:
        execution.guard(session, lock=True)
    return cleanup


def _run_resolver(
    datatable: DataTable,
    row_chunks: list[dict[str, Any]],
    *,
    execution: RowAgentExecution | None = None,
    resume_context: str | None = None,
    parent_projection_run_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    resolve_fn = _resolve_fn if _resolve_fn is not None else _default_resolve
    return _run_sync(
        resolve_fn(
            project_id=datatable.project_id,
            datatable_id=datatable.id,
            tenant_id=datatable.tenant_id,
            rows=row_chunks,
            session_factory=_get_session_factory(),
            execution=execution,
            resume_context=resume_context,
            parent_projection_run_id=parent_projection_run_id,
        )
    )


def _result(
    datatable_id: uuid.UUID,
    *,
    created: int,
    merged: int,
    reused: int = 0,
    failed_batches: list,
    cleanup: dict[str, int],
    run_id: str | None = None,
    needs_review: int = 0,
    entity_ids: list[str] | None = None,
    projection_run_id: str | None = None,
    skipped_reason: str | None = None,
) -> dict[str, Any]:
    return {
        "datatable_id": str(datatable_id),
        "projection_run_id": projection_run_id,
        "entities_created": created,
        "entities_merged": merged,
        "entities_reused": reused,
        "needs_review": needs_review,
        "failed_batches": failed_batches,
        "cleanup": cleanup,
        "run_id": run_id,
        "entity_ids": list(entity_ids or []),
        "skipped_reason": skipped_reason,
    }


_ASSET_REGISTRATION_KWARGS: dict[str, Any] = {
    "key": "tabular_agent_entities",
    "description": "Extracts ontology entities from DataTable rows with the agent loop.",
    "group": "ingestion",
    "partitions": TABULAR_AGENT_ENTITIES_PARTITION_SPEC,
}


def register_tabular_agent_entities_asset() -> None:
    asset(**_ASSET_REGISTRATION_KWARGS)(materialize_tabular_agent_entities)


register_tabular_agent_entities_asset()
