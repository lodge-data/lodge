"""Source implementation for GDELT DOC API queries."""

from __future__ import annotations

import asyncio
import logging
import time
from typing import TYPE_CHECKING, Any, Callable, ClassVar, Optional

import httpx

from backend.core.connectors.sources.base import Source, SourceOutputKind, Stream
from backend.core.connectors.sources.config_coerce import coerce_int
from backend.core.connectors.sources.errors import (
    ConnectorError,
    ConnectorErrorKind,
    classify_common_errors,
    classify_http_status_error,
    truncate_error_message,
)
from backend.core.connectors.sources.gdelt.config import (
    _DEFAULT_MAX_ARTICLES_PER_QUERY,
    _DEFAULT_OUTPUT_TABLE_NAME,
    _DEFAULT_TIMEOUT_SECONDS,
    _DEFAULT_USER_AGENT,
    _GDELT_DOC_API,
    _MAX_MAX_ARTICLES_PER_QUERY,
    _MAX_TIMEOUT_SECONDS,
    _MIN_MAX_ARTICLES_PER_QUERY,
    _MIN_TIMEOUT_SECONDS,
    _REQUEST_GAP_SECONDS,
    GDELTConfigError,
    GDELTFetchError,
    _coerce_queries,
    _coerce_timespan,
)
from backend.core.connectors.sources.gdelt.spec import build_gdelt_spec
from backend.core.connectors.sources.gdelt.stream import GDELTQueryStream
from backend.core.connectors.sources.http_retry import async_httpx_request_with_retries
from backend.core.connectors.sources.registry import SourceRegistry
from backend.core.connectors.sources.spec import ConfigSpec
from backend.core.connectors.sources.tabular_sync import commit_tabular_table

if TYPE_CHECKING:
    from sqlmodel import Session

logger = logging.getLogger(__name__)


@SourceRegistry.register
class GDELTSource(Source):
    """GDELT DOC API connector."""

    connector_type: ClassVar[str] = "gdelt"
    OUTPUT_KINDS = ("tables",)
    SCOPE_FIELDS: ClassVar[list[str]] = ["queries"]
    DEFAULT_ENTITY_MODEL = "latest_per_identity"

    @classmethod
    def predict_table_names(cls, config: dict[str, Any]) -> Optional[list[str]]:
        name = config.get("output_table_name")
        if isinstance(name, str) and name.strip():
            return [name.strip()]
        return [_DEFAULT_OUTPUT_TABLE_NAME]

    @classmethod
    def preview_output_kinds(cls, config: dict[str, Any]) -> tuple[SourceOutputKind, ...]:
        del config
        return ("tables",)

    def __init__(self, credentials: dict[str, Any], config: dict[str, Any]) -> None:
        super().__init__(credentials, config)

        self._queries: list[str] = _coerce_queries(config.get("queries"))
        self._timespan: str = _coerce_timespan(config.get("timespan"))
        self._max_articles_per_query: int = coerce_int(
            config.get("max_articles_per_query_per_sync"),
            field="max_articles_per_query_per_sync",
            default=_DEFAULT_MAX_ARTICLES_PER_QUERY,
            minimum=_MIN_MAX_ARTICLES_PER_QUERY,
            maximum=_MAX_MAX_ARTICLES_PER_QUERY,
            error_class=GDELTConfigError,
        )
        raw_name = config.get("output_table_name")
        self._output_table_name: str = (
            raw_name.strip()
            if isinstance(raw_name, str) and raw_name.strip()
            else _DEFAULT_OUTPUT_TABLE_NAME
        )
        raw_ua = config.get("user_agent")
        self._user_agent: str = (
            raw_ua.strip() if isinstance(raw_ua, str) and raw_ua.strip() else _DEFAULT_USER_AGENT
        )
        self._timeout_seconds: int = coerce_int(
            config.get("request_timeout_seconds"),
            field="request_timeout_seconds",
            default=_DEFAULT_TIMEOUT_SECONDS,
            minimum=_MIN_TIMEOUT_SECONDS,
            maximum=_MAX_TIMEOUT_SECONDS,
            error_class=GDELTConfigError,
        )

        self._accumulator: list[dict[str, Any]] = []
        self._pending_state: dict[str, dict[str, Any]] = {}
        #: Monotonic instant the next DOC API request may leave, so the
        #: queries of one run are spaced rather than bursted.
        self._next_request_at: float = 0.0
        self._queries_attempted = 0
        self._queries_failed = 0
        self._queries_throttled = 0

    def __repr__(self) -> str:
        return (
            f"<GDELTSource query_count={len(self._queries)} "
            f"output_table={self._output_table_name!r}>"
        )

    def check_connection(self) -> tuple[bool, Optional[str]]:
        if not self._queries:
            return True, None
        first = self._queries[0]
        params = {
            "query": first,
            "mode": "ArtList",
            "format": "json",
            "maxrecords": "1",
            "timespan": self._timespan,
        }
        try:
            with httpx.Client(timeout=15.0, headers={"User-Agent": self._user_agent}) as client:
                resp = client.get(_GDELT_DOC_API, params=params)
        except Exception as exc:
            common = classify_common_errors(exc)
            if common is not None:
                return False, common.message
            return False, truncate_error_message(exc)
        if resp.status_code == 400:
            return False, (
                f"GDELT DOC API rejected the query (HTTP 400). Check "
                f"that {first!r} is a valid GDELT query string."
            )
        if resp.status_code == 429:
            return False, "GDELT DOC API rate-limited the connection check."
        if resp.status_code >= 400:
            return False, f"GDELT DOC API returned HTTP {resp.status_code}."
        try:
            body = resp.json()
        except ValueError:
            return False, "GDELT DOC API returned non-JSON body."
        if not isinstance(body, dict) or "articles" not in body:
            return False, "GDELT DOC API response missing 'articles' field."
        return True, None

    def streams(self) -> list[Stream]:
        return [GDELTQueryStream(source=self, query=q) for q in self._queries]

    def materialized_source_path(self, stream: Stream) -> Optional[str]:
        del stream
        return f"gdelt:{self._output_table_name}"

    def finalize_sync(
        self,
        *,
        session_factory: Callable[[], "Session"],
        connector: Any,
        processed_document_ids: list[Any],
    ) -> dict[str, Any]:
        del processed_document_ids
        attempted = self._queries_attempted
        failed = self._queries_failed
        throttled = self._queries_throttled
        self._queries_attempted = self._queries_failed = self._queries_throttled = 0
        if attempted and failed == attempted:
            # Every query was refused, so this run knows nothing about the
            # world. Reporting success here is what let a throttled GDELT
            # read as a healthy connector while its layer went stale.
            self._accumulator.clear()
            raise GDELTFetchError(
                (
                    f"GDELT refused all {attempted} quer"
                    f"{'y' if attempted == 1 else 'ies'} this run"
                    + (" (rate limited)" if throttled else "")
                ),
                throttled=bool(throttled),
            )
        table = commit_tabular_table(
            session_factory=session_factory,
            connector=connector,
            rows=self._accumulator,
            display_name=self._output_table_name,
            source_path=f"gdelt:{self._output_table_name}",
            key_columns=["query", "url"],
        )
        self._accumulator.clear()
        if not table:
            return {}
        logger.info(
            "gdelt finalize_sync: connector=%s table=%s rows=%d mode=%s",
            connector.id,
            self._output_table_name,
            table["rows"],
            table["mode"],
        )
        return {"gdelt": {"tables": [table]}}

    @classmethod
    def spec(cls) -> ConfigSpec:
        return build_gdelt_spec(cls.connector_type)

    @staticmethod
    def categorize_error(exc: BaseException) -> ConnectorError:
        common = classify_common_errors(exc)
        if common is not None:
            return common
        if isinstance(exc, GDELTFetchError):
            return ConnectorError.from_kind(
                ConnectorErrorKind.RATE_LIMITED if exc.throttled else ConnectorErrorKind.UNKNOWN,
                message=truncate_error_message(exc),
            )
        if isinstance(exc, GDELTConfigError):
            return ConnectorError.from_kind(
                ConnectorErrorKind.CONFIG_INVALID,
                message=truncate_error_message(exc),
            )
        if isinstance(exc, httpx.HTTPStatusError):
            return classify_http_status_error(exc, status_400=ConnectorErrorKind.CONFIG_INVALID)
        if isinstance(exc, httpx.HTTPError):
            return ConnectorError.from_kind(
                ConnectorErrorKind.NETWORK,
                message=truncate_error_message(exc),
            )
        return ConnectorError.from_kind(
            ConnectorErrorKind.UNKNOWN,
            message=truncate_error_message(exc),
        )

    async def _pace(self) -> None:
        """Hold until this run's next DOC API request is allowed to leave."""

        wait = self._next_request_at - time.monotonic()
        if wait > 0:
            await asyncio.sleep(wait)
        self._next_request_at = time.monotonic() + _REQUEST_GAP_SECONDS

    async def _fetch_articles(
        self,
        client: httpx.AsyncClient,
        query: str,
    ) -> Optional[list[dict[str, Any]]]:
        self._queries_attempted += 1
        await self._pace()
        params: dict[str, str] = {
            "query": query,
            "mode": "ArtList",
            "format": "json",
            "maxrecords": str(self._max_articles_per_query),
            "timespan": self._timespan,
            "sort": "DateDesc",
        }
        try:
            resp = await async_httpx_request_with_retries(
                client, "GET", _GDELT_DOC_API, params=params
            )
        except httpx.HTTPError as exc:
            self._queries_failed += 1
            logger.warning(
                "gdelt: fetch failed query=%s error=%s",
                query[:80],
                truncate_error_message(exc),
            )
            return None
        if resp.status_code == 400:
            self._queries_failed += 1
            logger.warning(
                "gdelt: DOC API rejected query (400); skipping query=%s",
                query[:80],
            )
            return None
        if resp.status_code >= 400:
            self._queries_failed += 1
            if resp.status_code == 429:
                self._queries_throttled += 1
            logger.warning(
                "gdelt: DOC API returned HTTP %d for query=%s",
                resp.status_code,
                query[:80],
            )
            return None
        try:
            body = resp.json()
        except ValueError:
            self._queries_failed += 1
            logger.warning("gdelt: DOC API returned non-JSON for query=%s", query[:80])
            return None
        articles = body.get("articles") if isinstance(body, dict) else None
        if not isinstance(articles, list):
            return None
        return [article for article in articles if isinstance(article, dict)]
