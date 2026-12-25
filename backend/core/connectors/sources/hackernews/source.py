"""Source implementation for Hacker News ranking lists."""

from __future__ import annotations

import logging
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
from backend.core.connectors.sources.hackernews.config import (
    _DEFAULT_MAX_ITEMS_PER_STREAM,
    _DEFAULT_OUTPUT_TABLE_NAME,
    _DEFAULT_TIMEOUT_SECONDS,
    _DEFAULT_USER_AGENT,
    _HN_BASE,
    _MAX_MAX_ITEMS_PER_STREAM,
    _MAX_TIMEOUT_SECONDS,
    _MIN_MAX_ITEMS_PER_STREAM,
    _MIN_TIMEOUT_SECONDS,
    HackerNewsConfigError,
    _coerce_stream_list,
)
from backend.core.connectors.sources.hackernews.spec import build_hackernews_spec
from backend.core.connectors.sources.hackernews.stream import HackerNewsRankingStream
from backend.core.connectors.sources.http_retry import async_httpx_request_with_retries
from backend.core.connectors.sources.registry import SourceRegistry
from backend.core.connectors.sources.spec import ConfigSpec
from backend.core.connectors.sources.tabular_sync import commit_tabular_table

if TYPE_CHECKING:
    from sqlmodel import Session

logger = logging.getLogger(__name__)


@SourceRegistry.register
class HackerNewsSource(Source):
    """Hacker News read-only source."""

    connector_type: ClassVar[str] = "hackernews"
    OUTPUT_KINDS = ("tables",)
    SCOPE_FIELDS: ClassVar[list[str]] = ["streams"]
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

        self._streams: list[str] = _coerce_stream_list(config.get("streams"))
        self._max_items_per_stream: int = coerce_int(
            config.get("max_items_per_stream"),
            field="max_items_per_stream",
            default=_DEFAULT_MAX_ITEMS_PER_STREAM,
            minimum=_MIN_MAX_ITEMS_PER_STREAM,
            maximum=_MAX_MAX_ITEMS_PER_STREAM,
            error_class=HackerNewsConfigError,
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
            error_class=HackerNewsConfigError,
        )

        self._accumulator: list[dict[str, Any]] = []

    def __repr__(self) -> str:
        return (
            f"<HackerNewsSource streams={self._streams!r} output_table={self._output_table_name!r}>"
        )

    def check_connection(self) -> tuple[bool, Optional[str]]:
        url = f"{_HN_BASE}/maxitem.json"
        try:
            with httpx.Client(timeout=10.0, headers={"User-Agent": self._user_agent}) as client:
                resp = client.get(url)
        except Exception as exc:
            common = classify_common_errors(exc)
            if common is not None:
                return False, common.message
            return False, truncate_error_message(exc)
        if resp.status_code == 429:
            return False, "Hacker News API rate-limited the connection check."
        if resp.status_code >= 400:
            return False, f"Hacker News API returned HTTP {resp.status_code}."
        try:
            body = resp.json()
        except ValueError:
            return False, "Hacker News /maxitem.json returned non-JSON body."
        if not isinstance(body, int):
            return False, (
                f"Hacker News /maxitem.json returned {type(body).__name__}; expected an integer."
            )
        return True, None

    def streams(self) -> list[Stream]:
        return [HackerNewsRankingStream(source=self, stream_name=name) for name in self._streams]

    def materialized_source_path(self, stream: Stream) -> Optional[str]:
        del stream
        return f"hackernews:{self._output_table_name}"

    def finalize_sync(
        self,
        *,
        session_factory: Callable[[], "Session"],
        connector: Any,
        processed_document_ids: list[Any],
    ) -> dict[str, Any]:
        del processed_document_ids
        table = commit_tabular_table(
            session_factory=session_factory,
            connector=connector,
            rows=self._accumulator,
            display_name=self._output_table_name,
            source_path=f"hackernews:{self._output_table_name}",
            key_columns=["stream", "item_id"],
        )
        self._accumulator.clear()
        if not table:
            return {}
        logger.info(
            "hackernews finalize_sync: connector=%s table=%s rows=%d mode=%s",
            connector.id,
            self._output_table_name,
            table["rows"],
            table["mode"],
        )
        return {"hackernews": {"tables": [table]}}

    @classmethod
    def spec(cls) -> ConfigSpec:
        return build_hackernews_spec(cls.connector_type)

    @staticmethod
    def categorize_error(exc: BaseException) -> ConnectorError:
        common = classify_common_errors(exc)
        if common is not None:
            return common
        if isinstance(exc, HackerNewsConfigError):
            return ConnectorError.from_kind(
                ConnectorErrorKind.CONFIG_INVALID,
                message=truncate_error_message(exc),
            )
        if isinstance(exc, httpx.HTTPStatusError):
            return classify_http_status_error(exc)
        if isinstance(exc, httpx.HTTPError):
            return ConnectorError.from_kind(
                ConnectorErrorKind.NETWORK,
                message=truncate_error_message(exc),
            )
        return ConnectorError.from_kind(
            ConnectorErrorKind.UNKNOWN,
            message=truncate_error_message(exc),
        )

    async def _fetch_ranking_ids(
        self,
        client: httpx.AsyncClient,
        stream_name: str,
    ) -> Optional[list[int]]:
        url = f"{_HN_BASE}/{stream_name}.json"
        try:
            resp = await async_httpx_request_with_retries(client, "GET", url)
        except httpx.HTTPError as exc:
            logger.warning(
                "hackernews: list fetch failed stream=%s error=%s",
                stream_name,
                truncate_error_message(exc),
            )
            return None
        if resp.status_code >= 400:
            logger.warning(
                "hackernews: list returned HTTP %d; skipping stream=%s",
                resp.status_code,
                stream_name,
            )
            return None
        try:
            body = resp.json()
        except ValueError:
            logger.warning("hackernews: list stream=%s returned non-JSON body", stream_name)
            return None
        if not isinstance(body, list):
            logger.warning(
                "hackernews: list stream=%s returned %s; expected array",
                stream_name,
                type(body).__name__,
            )
            return None
        ids: list[int] = []
        for entry in body:
            if isinstance(entry, int) and entry > 0:
                ids.append(entry)
        return ids

    async def _fetch_item(
        self,
        client: httpx.AsyncClient,
        item_id: int,
    ) -> Optional[dict[str, Any]]:
        url = f"{_HN_BASE}/item/{item_id}.json"
        try:
            resp = await async_httpx_request_with_retries(client, "GET", url)
        except httpx.HTTPError as exc:
            logger.warning(
                "hackernews: item fetch failed id=%d error=%s",
                item_id,
                truncate_error_message(exc),
            )
            return None
        if resp.status_code >= 400:
            logger.warning(
                "hackernews: item id=%d returned HTTP %d",
                item_id,
                resp.status_code,
            )
            return None
        try:
            body = resp.json()
        except ValueError:
            logger.warning("hackernews: item id=%d returned non-JSON body", item_id)
            return None
        if not isinstance(body, dict):
            return None
        return body
