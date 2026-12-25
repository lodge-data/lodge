"""Resolve direct or DataTable-backed Web Pages inputs."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from backend.core.connectors.sources.web_pages.config import (
    MAX_URLS_PER_SYNC,
    WebPagesConfigError,
    public_url,
)


@dataclass(frozen=True)
class WebPageItem:
    url: str
    input_metadata: str | None = None
    preferred_method: str | None = None


def resolve_items(source: Any) -> list[WebPageItem]:
    if source._seed_mode == "list":
        return [WebPageItem(url=url) for url in source._configured_urls]
    if source._session_factory is None or source._connector_project_id is None:
        raise WebPagesConfigError("DataTable inputs require a bound connector runtime")

    from backend.core.tables.storage.tiered_read import TieredReadError, read_rows
    from backend.models.tables.data_tables import DataTable

    with source._session_factory() as session:
        table = session.get(DataTable, source._seed_datatable_id)
        if table is None:
            raise WebPagesConfigError(f"Seed DataTable {source._seed_datatable_id} not found")
        if table.project_id != source._connector_project_id:
            raise WebPagesConfigError("Seed DataTable belongs to a different project")
        try:
            result = read_rows(session, table, limit=MAX_URLS_PER_SYNC + 1)
        except TieredReadError as exc:
            raise WebPagesConfigError(f"Seed DataTable could not be read: {exc}") from exc

    if source._seed_column not in result.columns:
        raise WebPagesConfigError(
            f"Seed DataTable has no column {source._seed_column!r}. "
            f"Available columns: {result.columns}."
        )
    if len(result.rows) > MAX_URLS_PER_SYNC:
        raise WebPagesConfigError(
            f"Seed DataTable exceeds {MAX_URLS_PER_SYNC} rows; split the registry "
            "explicitly so no URLs are silently omitted."
        )
    seen: set[str] = set()
    host_decisions: dict[str, tuple[bool, str]] = {}
    items: list[WebPageItem] = []
    for row in result.rows:
        raw = row.get(source._seed_column)
        if not isinstance(raw, str) or not raw.strip():
            continue
        url = public_url(raw, host_decisions=host_decisions)
        if url in seen:
            continue
        seen.add(url)
        metadata = {key: value for key, value in row.items() if key != source._seed_column}
        raw_method = row.get("retrieval_method")
        preferred_method = raw_method if raw_method in {"http", "firecrawl"} else None
        items.append(
            WebPageItem(
                url=url,
                input_metadata=(
                    json.dumps(metadata, ensure_ascii=False, sort_keys=True, default=str)
                    if metadata
                    else None
                ),
                preferred_method=preferred_method,
            )
        )
    return items
