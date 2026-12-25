"""Managed-pipeline runtime for the geocode and web-enrichment nodes.

Both steps read the rows produced by upstream primitive-asset nodes, add
new columns per row, and emit every incoming row downstream. Rows the
provider cannot enrich pass through unchanged; the failure is recorded
on the row (``{prefix}error``) and in the node counts, never by dropping
the row.
"""

from __future__ import annotations

import contextvars
import re
from concurrent.futures import Future, ThreadPoolExecutor, as_completed
from datetime import datetime
from typing import Any

from sqlmodel import Session

import backend.modules.managed_pipelines.graph.execution as _execution_graph
import backend.modules.managed_pipelines.runs.state as _run_state
from backend.config import settings
from backend.core.jobs.cancel_flag import is_run_cancel_requested
from backend.core.web_search import (
    DDGSWebSearcher,
    SearXNGWebSearcher,
    WebSearchConfigurationError,
    WebSearchProviderError,
)
from backend.models.pipelines.enums import ManagedPipelineNodeType
from backend.models.pipelines.runs import ManagedPipelineRunNode
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines.enrichment_providers import (
    EnrichmentAuthError,
    EnrichmentProviderError,
    ExaWebEnricher,
    WebSearchResult,
)
from backend.modules.managed_pipelines.events.service import emit_node_progress_isolated
from backend.modules.managed_pipelines.function_inputs import function_inputs
from backend.modules.managed_pipelines.geocoding import (
    GeocodingCancelled,
    normalize_geocode_query,
    resolve_geocoding_queries,
)
from backend.modules.managed_pipelines.node_roles import (
    GEOCODED_ROWS_ROLE,
    WEB_ENRICHED_ROWS_ROLE,
)
from backend.modules.managed_pipelines.nodes.enrichment import (
    WEB_ENRICH_MAX_RESULTS_PER_ROW,
)
from backend.modules.managed_pipelines.service import ManagedPipelineValidationError
from backend.modules.managed_pipelines.typed_io import PRIMITIVE_ASSET_BUNDLE
from backend.modules.managed_pipelines.upstream_rows import upstream_output_rows

_ERROR_SAMPLE_CAP = 5
_WEB_SEARCH_MAX_CONCURRENCY = 16
_WEB_SEARCH_PROGRESS_INTERVAL = 5
_TEMPLATE_PLACEHOLDER = re.compile(r"\{([^{}]+)\}")

EXA_KEY_HELP = (
    "set the exa_api_key secret in Admin > Config or the LODGE_EXA_API_KEY environment variable"
)
_PIPELINE_WEB_SEARCH_PROVIDERS = frozenset({"ddgs", "searxng", "exa"})


def dispatch_enrichment_node(
    session: Session,
    *,
    definition_node: _execution_graph.ExecutionNode,
    run_node: ManagedPipelineRunNode,
    run_nodes: dict[str, ManagedPipelineRunNode],
    now: datetime,
) -> None:
    if definition_node.node_type == ManagedPipelineNodeType.GEOCODE.value:
        _dispatch_geocode(session, definition_node, run_node, run_nodes, now)
        return
    if definition_node.node_type == ManagedPipelineNodeType.WEB_ENRICH.value:
        _dispatch_web_enrich(session, definition_node, run_node, run_nodes, now)
        return
    raise ManagedPipelineValidationError(
        f"node type {definition_node.node_type!r} is not an enrichment node"
    )


def _dispatch_geocode(
    session: Session,
    definition_node: _execution_graph.ExecutionNode,
    run_node: ManagedPipelineRunNode,
    run_nodes: dict[str, ManagedPipelineRunNode],
    now: datetime,
) -> None:
    config = definition_node.config
    address_field = str(config.get("address_field") or "address")
    query_template = str(config.get("query_template") or "").strip()
    prefix = str(config.get("output_prefix") or "geo_")
    # No output-role filter: enrichment steps accept rows from any
    # producer; the shared reader hydrates materialized datatable outputs.
    rows = upstream_output_rows(
        session,
        project_id=run_node.project_id,
        tenant_id=run_node.tenant_id,
        definition_node=definition_node,
        run_nodes=run_nodes,
        roles=None,
    )
    # ``session.commit()`` below expires ORM attributes. Reading
    # ``run_node.run_id`` for every provider row would therefore check out a
    # database connection and hold it idle for the entire rate-limited loop.
    # Managed Postgres can close that idle SSL connection before the loop
    # finishes, turning a clean cancel/finalize into an OperationalError.
    run_id = run_node.run_id
    _run_state.mark_node_running(run_node, now)
    session.add(run_node)
    session.flush()
    # Publish the running state before the rate-limited provider loop. Without
    # this commit, another scheduler nudge can still see the node as pending
    # and start a duplicate geocoding pass while this one is in flight.
    session.commit()

    queries = [
        normalize_geocode_query(
            _render_query_template(query_template, row)
            if query_template
            else _cell_text(row.get(address_field))
        )
        for row in rows
    ]
    try:
        resolution = resolve_geocoding_queries(
            session,
            tenant_id=run_node.tenant_id,
            project_id=run_node.project_id,
            queries=queries,
            should_cancel=lambda: is_run_cancel_requested(run_id),
        )
    except GeocodingCancelled as exc:
        raise ManagedPipelineValidationError("geocoding cancelled by operator") from exc

    out_rows: list[dict[str, Any]] = []
    error_samples: list[dict[str, Any]] = []
    geocoded = no_match = skipped = row_errors = 0
    for index, (row, query) in enumerate(zip(rows, queries, strict=True)):
        if is_run_cancel_requested(run_id):
            raise ManagedPipelineValidationError("geocoding cancelled by operator")
        out = dict(row)
        out_rows.append(out)
        if not query:
            skipped += 1
            continue
        outcome = resolution.outcomes[query]
        if isinstance(outcome, EnrichmentProviderError):
            row_errors += 1
            out[f"{prefix}error"] = str(outcome)
            _record_error_sample(
                error_samples,
                message=str(outcome),
                kind=type(outcome).__name__,
                node_key=definition_node.node_key,
                row_index=index,
            )
            continue
        if outcome is None:
            no_match += 1
            continue
        out[f"{prefix}latitude"] = outcome.latitude
        out[f"{prefix}longitude"] = outcome.longitude
        out[f"{prefix}display_name"] = outcome.display_name
        geocoded += 1

    if error_samples:
        run_node.error_samples = error_samples
    _run_state.mark_node_succeeded(
        run_node,
        now=now,
        counts={
            "rows": len(out_rows),
            "geocoded": geocoded,
            "no_match": no_match,
            "skipped_no_address": skipped,
            "row_errors": row_errors,
            "unique_queries": len(set(query for query in queries if query)),
            "cache_hits": resolution.cache_hits,
            "provider_requests": resolution.provider_requests,
        },
        output_assets=[
            {
                "asset_kind": PRIMITIVE_ASSET_BUNDLE,
                "role": GEOCODED_ROWS_ROLE,
                "rows": out_rows,
                "row_count": len(out_rows),
                "provider": resolution.provider,
            }
        ],
    )
    session.add(run_node)


def _dispatch_web_enrich(
    session: Session,
    definition_node: _execution_graph.ExecutionNode,
    run_node: ManagedPipelineRunNode,
    run_nodes: dict[str, ManagedPipelineRunNode],
    now: datetime,
) -> None:
    config = definition_node.config
    query_template = str(config.get("query_template") or "").strip()
    if not query_template:
        raise ManagedPipelineValidationError(
            "web enrichment requires a query_template with {column_name} placeholders"
        )
    results_per_row = _bounded_int(
        config.get("results_per_row"),
        default=1,
        minimum=1,
        maximum=WEB_ENRICH_MAX_RESULTS_PER_ROW,
    )
    concurrency = _bounded_int(
        config.get("concurrency"),
        default=4,
        minimum=1,
        maximum=_WEB_SEARCH_MAX_CONCURRENCY,
    )
    prefix = str(config.get("output_prefix") or "web_")
    provider = (
        str(config.get("provider") or settings.web_search_default_provider or "ddgs")
        .strip()
        .lower()
    )
    if provider not in _PIPELINE_WEB_SEARCH_PROVIDERS:
        choices = ", ".join(sorted(_PIPELINE_WEB_SEARCH_PROVIDERS))
        raise ManagedPipelineValidationError(f"web enrichment provider must be one of: {choices}")
    rows = _enrichment_input_rows(session, definition_node, run_node, run_nodes)
    rendered_queries = [_render_query_template(query_template, row) for row in rows]
    distinct_queries = list(dict.fromkeys(query for query in rendered_queries if query))
    _run_state.mark_node_running(run_node, now)
    run_node.counts = {
        "phase": "searching",
        "phase_label": "Searching public web",
        "queries_total": len(distinct_queries),
        "queries_completed": 0,
        "concurrency": concurrency,
        "provider": provider,
    }
    session.add(run_node)
    session.flush()
    # Progress is written through an isolated session while provider calls
    # execute. Commit this state first so the progress writer cannot block on
    # the current transaction's run-node lock.
    session.commit()

    lookups = _search_distinct_queries(
        provider=provider,
        queries=distinct_queries,
        results_per_row=results_per_row,
        concurrency=concurrency,
        run_node=run_node,
    )
    out_rows: list[dict[str, Any]] = []
    error_samples: list[dict[str, Any]] = []
    enriched = no_results = skipped = row_errors = 0
    for index, (row, query) in enumerate(zip(rows, rendered_queries, strict=True)):
        out = dict(row)
        out_rows.append(out)
        if not query:
            skipped += 1
            continue
        out[f"{prefix}provider"] = provider
        out[f"{prefix}retrieved_at"] = now.isoformat()
        outcome = lookups[query]
        if isinstance(outcome, (EnrichmentProviderError, WebSearchProviderError)):
            row_errors += 1
            out[f"{prefix}error"] = str(outcome)
            _record_error_sample(
                error_samples,
                message=str(outcome),
                kind=type(outcome).__name__,
                node_key=definition_node.node_key,
                row_index=index,
            )
            continue
        if not outcome:
            no_results += 1
            continue
        for position, result in enumerate(outcome[:results_per_row], start=1):
            suffix = "" if position == 1 else f"_{position}"
            out[f"{prefix}title{suffix}"] = result.title
            out[f"{prefix}url{suffix}"] = result.url
            out[f"{prefix}snippet{suffix}"] = result.snippet
            out[f"{prefix}source_engine{suffix}"] = result.source_engine
        enriched += 1

    if error_samples:
        run_node.error_samples = error_samples
    _run_state.mark_node_succeeded(
        run_node,
        now=now,
        counts={
            "rows": len(out_rows),
            "enriched": enriched,
            "no_results": no_results,
            "skipped_empty_query": skipped,
            "row_errors": row_errors,
        },
        output_assets=[
            {
                "asset_kind": PRIMITIVE_ASSET_BUNDLE,
                "role": WEB_ENRICHED_ROWS_ROLE,
                "rows": out_rows,
                "row_count": len(out_rows),
            }
        ],
    )
    session.add(run_node)


def _search_distinct_queries(
    *,
    provider: str,
    queries: list[str],
    results_per_row: int,
    concurrency: int,
    run_node: ManagedPipelineRunNode,
) -> dict[str, list[WebSearchResult] | EnrichmentProviderError | WebSearchProviderError]:
    if not queries:
        return {}
    if is_run_cancel_requested(run_node.run_id):
        raise ManagedPipelineValidationError("web enrichment cancelled by operator")

    enricher = _build_web_searcher(provider)
    worker_count = min(concurrency, len(queries))
    executor = ThreadPoolExecutor(
        max_workers=worker_count,
        thread_name_prefix="pipeline-web-search",
    )
    futures: dict[Future[list[WebSearchResult]], str] = {
        executor.submit(
            contextvars.copy_context().run,
            enricher.search,
            query,
            num_results=results_per_row,
        ): query
        for query in queries
    }
    outcomes: dict[
        str,
        list[WebSearchResult] | EnrichmentProviderError | WebSearchProviderError,
    ] = {}
    completed = 0
    cancelled = False
    try:
        for future in as_completed(futures):
            if is_run_cancel_requested(run_node.run_id):
                cancelled = True
                for pending in futures:
                    pending.cancel()
                raise ManagedPipelineValidationError("web enrichment cancelled by operator")
            query = futures[future]
            try:
                outcomes[query] = future.result()
            except EnrichmentAuthError as exc:
                raise ManagedPipelineValidationError(
                    f"the web search provider rejected the Exa API key; {EXA_KEY_HELP}"
                ) from exc
            except WebSearchConfigurationError as exc:
                cancelled = True
                for pending in futures:
                    pending.cancel()
                raise ManagedPipelineValidationError(str(exc)) from exc
            except (EnrichmentProviderError, WebSearchProviderError) as exc:
                outcomes[query] = exc
            completed += 1
            if completed == len(queries) or completed % _WEB_SEARCH_PROGRESS_INTERVAL == 0:
                emit_node_progress_isolated(
                    run_id=run_node.run_id,
                    node_key=run_node.node_key,
                    phase=f"web_search_{completed // _WEB_SEARCH_PROGRESS_INTERVAL}",
                    phase_label="Searching public web",
                    message=f"Searched {completed} of {len(queries)} unique queries",
                    counts={
                        "queries_total": len(queries),
                        "queries_completed": completed,
                        "concurrency": worker_count,
                        "provider": provider,
                    },
                )
    finally:
        executor.shutdown(wait=not cancelled, cancel_futures=cancelled)
    return outcomes


def _enrichment_input_rows(
    session: Session,
    definition_node: _execution_graph.ExecutionNode,
    run_node: ManagedPipelineRunNode,
    run_nodes: dict[str, ManagedPipelineRunNode],
) -> list[dict[str, Any]]:
    """Hydrate direct table inputs or consume ordinary upstream row bundles."""

    if not definition_node.config.get("static_input_assets"):
        return upstream_output_rows(
            session,
            project_id=run_node.project_id,
            tenant_id=run_node.tenant_id,
            definition_node=definition_node,
            run_nodes=run_nodes,
            roles=None,
        )
    project = session.get(Project, run_node.project_id)
    if project is None:
        raise ManagedPipelineValidationError("web enrichment project was not found")
    rows: list[dict[str, Any]] = []
    for item in function_inputs(session, project, definition_node, run_nodes):
        raw_rows = item.get("rows")
        if isinstance(raw_rows, list):
            rows.extend(row for row in raw_rows if isinstance(row, dict))
    return rows


def _build_web_searcher(
    provider: str,
) -> DDGSWebSearcher | SearXNGWebSearcher | ExaWebEnricher:
    try:
        if provider == "ddgs":
            return DDGSWebSearcher()
        if provider == "searxng":
            return SearXNGWebSearcher(base_url=str(settings.searxng_base_url or ""))
        if provider != "exa":
            raise WebSearchConfigurationError(f"unsupported web search provider {provider!r}")
    except WebSearchConfigurationError as exc:
        raise ManagedPipelineValidationError(str(exc)) from exc

    from backend.core.agent.web_search_tool import pipeline_exa_api_key

    api_key = pipeline_exa_api_key(str(settings.exa_api_key or ""))
    if not api_key:
        raise ManagedPipelineValidationError(
            f"web enrichment with Exa requires an API key; {EXA_KEY_HELP}"
        )
    return ExaWebEnricher(
        api_key=api_key,
        search_api_url=str(settings.exa_search_api_url),
    )


def _render_query_template(template: str, row: dict[str, Any]) -> str:
    """Substitute ``{column_name}`` placeholders with the row's values.

    Missing columns render as empty strings so one sparse row cannot
    fail the whole step.
    """

    def substitute(match: re.Match[str]) -> str:
        return _cell_text(row.get(match.group(1).strip()))

    return _TEMPLATE_PLACEHOLDER.sub(substitute, template).strip()


def _record_error_sample(
    samples: list[dict[str, Any]],
    *,
    message: str,
    kind: str,
    node_key: str,
    row_index: int,
) -> None:
    if len(samples) >= _ERROR_SAMPLE_CAP:
        return
    samples.append(
        _run_state.build_error_sample(
            message=message,
            kind=kind,
            where=f"node_key={node_key}",
            row_index=row_index,
        )
    )


def _cell_text(value: Any) -> str:
    if value is None:
        return ""
    text = str(value).strip()
    return "" if text.lower() in {"nan", "none", "null"} else text


def _bounded_int(value: Any, *, default: int, minimum: int, maximum: int) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        parsed = default
    return min(max(parsed, minimum), maximum)
