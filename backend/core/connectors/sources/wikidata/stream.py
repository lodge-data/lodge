"""Wikidata query stream implementation."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, AsyncIterator, ClassVar, Optional

import httpx

from backend.core.connectors.sources.base import StateMode, Stream, StreamRecord, SyncMode
from backend.core.connectors.sources.errors import truncate_error_message
from backend.core.connectors.sources.http_retry import async_httpx_request_with_retries
from backend.core.connectors.sources.wikidata.config import _WIKIDATA_SPARQL_ENDPOINT
from backend.core.connectors.sources.wikidata.records import (
    _pick_primary_key_var,
    _row_from_binding,
)

if TYPE_CHECKING:
    from backend.core.connectors.sources.wikidata.source import WikidataSource

logger = logging.getLogger(__name__)


class WikidataQueryStream(Stream):
    """Single stream per source: runs the configured SPARQL query."""

    state_mode: ClassVar[StateMode] = "internal"
    cursor_field: ClassVar[Optional[str]] = None
    emit_documents: ClassVar[bool] = False

    def __init__(self, *, source: WikidataSource) -> None:
        self._source = source
        self.name = source._output_table_name  # type: ignore[misc]
        self.primary_key = "wikidata_row"  # type: ignore[misc]

    async def read_records(
        self,
        sync_mode: SyncMode,
        stream_state: Optional[dict[str, Any]] = None,
    ) -> AsyncIterator[StreamRecord]:
        del sync_mode, stream_state
        headers = {
            "User-Agent": self._source._user_agent,
            "Accept": "application/sparql-results+json",
        }
        async with httpx.AsyncClient(
            timeout=self._source._timeout_seconds,
            headers=headers,
        ) as client:
            try:
                resp = await async_httpx_request_with_retries(
                    client,
                    "GET",
                    _WIKIDATA_SPARQL_ENDPOINT,
                    params={"query": self._source._query},
                )
            except httpx.HTTPError as exc:
                logger.warning(
                    "wikidata: query fetch failed error=%s",
                    truncate_error_message(exc),
                )
                yield StreamRecord(
                    data={"status": "error", "error": truncate_error_message(exc)},
                    file_info=None,
                )
                return
            if resp.status_code >= 400:
                logger.warning("wikidata: WDQS returned HTTP %d", resp.status_code)
                yield StreamRecord(
                    data={
                        "status": "error",
                        "error": f"WDQS returned HTTP {resp.status_code}",
                    },
                    file_info=None,
                )
                return
            try:
                body = resp.json()
            except ValueError:
                logger.warning("wikidata: WDQS returned non-JSON body")
                yield StreamRecord(
                    data={"status": "error", "error": "WDQS returned non-JSON body"},
                    file_info=None,
                )
                return
            if not isinstance(body, dict):
                return

            head = body.get("head")
            variables = head.get("vars") if isinstance(head, dict) else None
            if not isinstance(variables, list) or not variables:
                logger.warning("wikidata: response missing 'head.vars'")
                return
            variables = [v for v in variables if isinstance(v, str)]
            if not variables:
                return
            self._source._variables = variables
            self._source._chosen_pk_var = _pick_primary_key_var(
                variables, self._source._primary_key_var
            )
            self.primary_key = self._source._chosen_pk_var  # type: ignore[misc]

            results = body.get("results")
            bindings = results.get("bindings") if isinstance(results, dict) else None
            if not isinstance(bindings, list):
                return

            synced_at = datetime.now(timezone.utc).isoformat()
            emitted = 0
            for binding in bindings:
                if emitted >= self._source._max_results:
                    logger.info(
                        "wikidata: hit max_results=%d cap; truncating",
                        self._source._max_results,
                    )
                    break
                if not isinstance(binding, dict):
                    continue
                row = _row_from_binding(
                    binding=binding,
                    variables=variables,
                    synced_at=synced_at,
                )
                if row.get(self._source._chosen_pk_var) is None:
                    continue
                self._source._accumulator.append(row)
                emitted += 1
                yield StreamRecord(data=row, file_info=None)
