"""Seed item resolution for Firecrawl connector syncs."""

from __future__ import annotations

from typing import Any

from backend.core.connectors.sources.firecrawl.config import (
    _MAX_ITEMS_PER_SYNC,
    OPERATION_CRAWL,
    OPERATION_EXTRACT,
    OPERATION_MAP,
    OPERATION_SCRAPE,
    OPERATION_SEARCH,
    FirecrawlConfigError,
    _render_query_template,
)


def resolve_items(source: Any) -> list[str]:
    """Return the item list for this sync.

    For scrape/map/crawl, non-``http(s)://`` rows in a seed DataTable
    are dropped silently (they would 400 from Firecrawl anyway).
    For search, every non-blank string is kept verbatim.
    """
    if source._seed_mode == "list":
        return list(source._configured_items)

    if source._session_factory is None or source._connector_project_id is None:
        raise FirecrawlConfigError(
            "Firecrawl seed_mode='datatable' requires the runtime to "
            "bind a session factory + connector. This is normally done "
            "automatically by the worker; if you see this from a test, "
            "call source.bind_runtime(session_factory=..., "
            "connector=...) after construction."
        )
    assert source._seed_datatable_id is not None
    assert source._seed_column is not None or source._query_template is not None

    from backend.core.tables.storage.tiered_read import TieredReadError, read_rows
    from backend.models.tables.data_tables import DataTable

    with source._session_factory() as session:
        dt = session.get(DataTable, source._seed_datatable_id)
        if dt is None:
            raise FirecrawlConfigError(f"Seed DataTable {source._seed_datatable_id} not found.")
        if dt.project_id != source._connector_project_id:
            raise FirecrawlConfigError(
                f"Seed DataTable {source._seed_datatable_id} belongs "
                "to a different project than the connector."
            )
        try:
            result = read_rows(session, dt, limit=_MAX_ITEMS_PER_SYNC)
        except TieredReadError as exc:
            raise FirecrawlConfigError(f"Seed DataTable {dt.id} could not be read: {exc}") from exc

    uses_query_template = (
        source._query_template is not None and source._operation == OPERATION_SEARCH
    )
    column = None if uses_query_template else source._seed_column
    if column is not None and column not in result.columns:
        raise FirecrawlConfigError(
            f"Seed DataTable {source._seed_datatable_id} has no column "
            f"named {column!r}. Available columns: {result.columns}."
        )

    require_http = source._operation in (
        OPERATION_SCRAPE,
        OPERATION_EXTRACT,
        OPERATION_MAP,
        OPERATION_CRAWL,
    )

    seen: set[str] = set()
    items: list[str] = []
    for row in result.rows:
        if uses_query_template:
            assert source._query_template is not None
            stripped = _render_query_template(
                source._query_template,
                row,
                result.columns,
            )
        else:
            assert column is not None
            raw = row.get(column)
            if not isinstance(raw, str):
                continue
            stripped = raw.strip()
        if not stripped or stripped in seen:
            continue
        if require_http and not (stripped.startswith("http://") or stripped.startswith("https://")):
            continue
        seen.add(stripped)
        items.append(stripped)
        if len(items) >= _MAX_ITEMS_PER_SYNC:
            break
    return items
