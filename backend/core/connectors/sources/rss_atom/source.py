"""Registered RSS / Atom connector source."""

from __future__ import annotations

import asyncio
import logging
import uuid
from typing import TYPE_CHECKING, Any, Callable, ClassVar, Optional

import feedparser  # type: ignore[import-untyped]
import httpx

from backend.core.connectors.sources.base import Source, SourceOutputKind, Stream
from backend.core.connectors.sources.config_coerce import (
    coerce_int,
    coerce_url_list,
    coerce_uuid,
)
from backend.core.connectors.sources.errors import (
    ConnectorError,
    ConnectorErrorKind,
    classify_common_errors,
    classify_http_status_error,
    truncate_error_message,
)
from backend.core.connectors.sources.http_retry import async_httpx_stream_request_with_retries
from backend.core.connectors.sources.registry import SourceRegistry
from backend.core.connectors.sources.rss_atom.config import (
    _DEFAULT_INITIAL_LOOKBACK_DAYS,
    _DEFAULT_MAX_ENTRIES_PER_FEED,
    _DEFAULT_OUTPUT_TABLE_NAME,
    _DEFAULT_TIMEOUT_SECONDS,
    _DEFAULT_USER_AGENT,
    _MAX_FEED_BODY_BYTES,
    _MAX_FEEDS_PER_SYNC,
    _MAX_INITIAL_LOOKBACK_DAYS,
    _MAX_MAX_ENTRIES_PER_FEED,
    _MAX_REDIRECTS_PER_FEED,
    _MAX_TIMEOUT_SECONDS,
    _MIN_INITIAL_LOOKBACK_DAYS,
    _MIN_MAX_ENTRIES_PER_FEED,
    _MIN_TIMEOUT_SECONDS,
    RSSAtomConfigError,
    _is_safe_feed_url,
    _strip_url_credentials,
    feed_display_name,
)
from backend.core.connectors.sources.rss_atom.spec import rss_atom_config_spec
from backend.core.connectors.sources.rss_atom.stream import RSSAtomEntriesStream
from backend.core.connectors.sources.spec import ConfigSpec
from backend.core.connectors.sources.tabular_sync import commit_tabular_table
from backend.core.io.http_body import (
    BodyTooLargeError,
    BoundedBodyTransport,
    aread_bounded_body,
    bounded_request_headers,
)

if TYPE_CHECKING:
    from sqlmodel import Session

logger = logging.getLogger(__name__)

_FEED_KIND = "feed"
_REDIRECT_REASON = (
    "The feed URL redirects without a usable destination or too many times. "
    "Use its final address, or remove it from this connection's feeds."
)


@SourceRegistry.register
class RSSAtomSource(Source):
    """RSS / Atom feed connector."""

    connector_type: ClassVar[str] = "rss_atom"
    OUTPUT_KINDS = ("tables",)
    SCOPE_FIELDS: ClassVar[list[str]] = [
        "seed_mode",
        "feed_urls",
        "seed_datatable_id",
    ]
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

        seed_mode = config.get("seed_mode")
        if seed_mode not in ("list", "datatable"):
            raise RSSAtomConfigError("config.seed_mode must be 'list' or 'datatable'.")
        self._seed_mode: str = seed_mode

        self._configured_feed_urls: list[str] = []
        self._seed_datatable_id: Optional[uuid.UUID] = None
        self._seed_url_column: Optional[str] = None

        if seed_mode == "list":
            urls = coerce_url_list(
                config.get("feed_urls"),
                field="feed_urls",
                allow_empty=True,
                error_class=RSSAtomConfigError,
            )
            if not urls:
                raise RSSAtomConfigError(
                    "config.feed_urls must contain at least one http(s) URL when seed_mode='list'."
                )
            self._configured_feed_urls = urls
        else:
            self._seed_datatable_id = coerce_uuid(
                config.get("seed_datatable_id"),
                field="seed_datatable_id",
                error_class=RSSAtomConfigError,
            )
            column = config.get("seed_url_column")
            if not isinstance(column, str) or not column.strip():
                raise RSSAtomConfigError(
                    "config.seed_url_column must be a non-empty string when seed_mode='datatable'."
                )
            self._seed_url_column = column.strip()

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
            error_class=RSSAtomConfigError,
        )
        self._max_entries_per_feed: int = coerce_int(
            config.get("max_entries_per_feed_per_sync"),
            field="max_entries_per_feed_per_sync",
            default=_DEFAULT_MAX_ENTRIES_PER_FEED,
            minimum=_MIN_MAX_ENTRIES_PER_FEED,
            maximum=_MAX_MAX_ENTRIES_PER_FEED,
            error_class=RSSAtomConfigError,
        )
        self._initial_lookback_days: int = coerce_int(
            config.get("initial_lookback_days"),
            field="initial_lookback_days",
            default=_DEFAULT_INITIAL_LOOKBACK_DAYS,
            minimum=_MIN_INITIAL_LOOKBACK_DAYS,
            maximum=_MAX_INITIAL_LOOKBACK_DAYS,
            error_class=RSSAtomConfigError,
        )

        self._session_factory: Optional[Callable[[], "Session"]] = None
        self._connector_project_id: Optional[uuid.UUID] = None
        self._accumulator: list[dict[str, Any]] = []
        self._pending_feeds_state: dict[str, dict[str, Any]] = {}

    def __repr__(self) -> str:
        return (
            f"<RSSAtomSource seed_mode={self._seed_mode!r} "
            f"output_table={self._output_table_name!r}>"
        )

    def bind_runtime(
        self,
        *,
        session_factory: Callable[[], "Session"],
        connector: Any,
    ) -> None:
        self._session_factory = session_factory
        self._connector_project_id = getattr(connector, "project_id", None)

    def check_connection(self) -> tuple[bool, Optional[str]]:
        if self._seed_mode == "datatable":
            return True, None
        if not self._configured_feed_urls:
            return True, None
        first_url = self._configured_feed_urls[0]
        safe_url = _strip_url_credentials(first_url)
        safe, reason = _is_safe_feed_url(first_url)
        if not safe:
            return False, f"refusing to probe {safe_url}: {reason}"
        try:
            from lodge_egress import GuardedTransport

            with httpx.Client(
                timeout=10.0,
                headers={"User-Agent": self._user_agent},
                transport=BoundedBodyTransport(_MAX_FEED_BODY_BYTES, GuardedTransport()),
                follow_redirects=False,
                trust_env=False,
            ) as client:
                resp = client.get(first_url)
        except BodyTooLargeError:
            return False, f"Feed at {safe_url} is over the {_MAX_FEED_BODY_BYTES}-byte limit."
        except Exception as exc:
            common = classify_common_errors(exc)
            if common is not None:
                return False, common.message
            return False, truncate_error_message(exc)
        if resp.status_code in (401, 403):
            return False, (
                f"Feed at {safe_url} requires authentication; the rss_atom "
                "connector supports public feeds only."
            )
        if resp.status_code == 429:
            return False, f"Feed at {safe_url} rate-limited the connection check."
        if resp.status_code >= 400:
            return False, f"Feed at {safe_url} returned HTTP {resp.status_code}."
        parsed = feedparser.parse(resp.content)
        feed_meta = getattr(parsed, "feed", None)
        title = getattr(feed_meta, "title", None) if feed_meta is not None else None
        entries = getattr(parsed, "entries", None) or []
        if not title and not entries:
            return False, (
                f"Response from {safe_url} did not parse as RSS or Atom (no feed title or entries)."
            )
        return True, None

    def streams(self) -> list[Stream]:
        return [RSSAtomEntriesStream(source=self)]

    def materialized_source_path(self, stream: Stream) -> Optional[str]:
        del stream
        return f"rss_atom:{self._output_table_name}"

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
            source_path=f"rss_atom:{self._output_table_name}",
            key_columns=["feed_url", "entry_id"],
        )
        self._accumulator.clear()
        if not table:
            return {}
        logger.info(
            "rss_atom finalize_sync: connector=%s table=%s rows=%d mode=%s",
            connector.id,
            self._output_table_name,
            table["rows"],
            table["mode"],
        )
        return {"rss_atom": {"tables": [table]}}

    @classmethod
    def spec(cls) -> ConfigSpec:
        return rss_atom_config_spec(cls.connector_type)

    @staticmethod
    def categorize_error(exc: BaseException) -> ConnectorError:
        common = classify_common_errors(exc)
        if common is not None:
            return common
        if isinstance(exc, RSSAtomConfigError):
            return ConnectorError.from_kind(
                ConnectorErrorKind.CONFIG_INVALID,
                message=truncate_error_message(exc),
            )
        if isinstance(exc, httpx.HTTPStatusError):
            return classify_http_status_error(
                exc,
                status_401=ConnectorErrorKind.AUTH_REVOKED,
                status_403=ConnectorErrorKind.AUTH_REVOKED,
            )
        if isinstance(exc, httpx.HTTPError):
            return ConnectorError.from_kind(
                ConnectorErrorKind.NETWORK,
                message=truncate_error_message(exc),
            )
        return ConnectorError.from_kind(
            ConnectorErrorKind.UNKNOWN,
            message=truncate_error_message(exc),
        )

    def _resolve_feed_urls(self) -> list[str]:
        if self._seed_mode == "list":
            return list(self._configured_feed_urls)

        if self._session_factory is None or self._connector_project_id is None:
            raise RSSAtomConfigError(
                "rss_atom seed_mode='datatable' requires the runtime to "
                "bind a session factory + connector. This is normally done "
                "automatically by the worker; if you see this from a test, "
                "call source.bind_runtime(session_factory=..., "
                "connector=...) after construction."
            )
        assert self._seed_datatable_id is not None
        assert self._seed_url_column is not None

        from backend.core.tables.storage.tiered_read import TieredReadError, read_rows
        from backend.models.tables.data_tables import DataTable

        column = self._seed_url_column
        with self._session_factory() as session:
            dt = session.get(DataTable, self._seed_datatable_id)
            if dt is None:
                raise RSSAtomConfigError(f"Seed DataTable {self._seed_datatable_id} not found.")
            if dt.project_id != self._connector_project_id:
                raise RSSAtomConfigError(
                    f"Seed DataTable {self._seed_datatable_id} belongs to a "
                    "different project than the connector."
                )
            try:
                result = read_rows(session, dt, limit=_MAX_FEEDS_PER_SYNC)
            except TieredReadError as exc:
                raise RSSAtomConfigError(
                    f"Seed DataTable {dt.id} could not be read: {exc}"
                ) from exc

        if column not in result.columns:
            raise RSSAtomConfigError(
                f"Seed DataTable {self._seed_datatable_id} has no column "
                f"named {column!r}. Available columns: {result.columns}."
            )

        seen: set[str] = set()
        urls: list[str] = []
        for row in result.rows:
            raw = row.get(column)
            if not isinstance(raw, str):
                continue
            stripped = raw.strip()
            if not stripped or stripped in seen:
                continue
            if not (stripped.startswith("http://") or stripped.startswith("https://")):
                continue
            seen.add(stripped)
            urls.append(stripped)
            if len(urls) >= _MAX_FEEDS_PER_SYNC:
                break
        return urls

    def _skip_feed(self, feed_url: str, reason: str) -> None:
        self.skipped_items.add(_FEED_KIND, feed_display_name(feed_url), reason)

    def raise_if_no_feed_readable(self, feed_urls: list[str]) -> None:
        """Fail the sync when every feed it was given was skipped."""
        names = [feed_display_name(url) for url in feed_urls]
        self.skipped_items.fail_if_all_skipped(names, RSSAtomConfigError)

    async def _fetch_feed_bytes(
        self,
        client: httpx.AsyncClient,
        feed_url: str,
    ) -> Optional[bytes]:
        """Fetch one feed; None, with the feed recorded as skipped, when it cannot be read.

        Each feed is its own site, so one site being down, gone, or refusing
        Lodge says nothing about the others: the feed is skipped and recorded
        and the rest sync. The skip clears on the next sync that reads it.
        """
        if client.follow_redirects:
            # Every redirect hop is checked against the SSRF guard below, so
            # the client must hand redirects back instead of following them.
            raise ValueError("RSS feed fetches need a client with follow_redirects=False")
        current_url = feed_url
        for redirect_index in range(_MAX_REDIRECTS_PER_FEED + 1):
            safe, reason = _is_safe_feed_url(current_url)
            if not safe:
                # The detailed reason can name resolved internal addresses, so
                # it goes to the server log only, never to the stored skip.
                logger.info("RSS feed %s refused: %s", feed_display_name(feed_url), reason)
                self._skip_feed(
                    feed_url,
                    "Lodge will not fetch this address because it is not a public web address. "
                    "Use a public http or https feed URL, or remove it from this "
                    "connection's feeds.",
                )
                return None
            try:
                resp = await async_httpx_stream_request_with_retries(
                    client,
                    "GET",
                    current_url,
                    headers=bounded_request_headers(),
                )
            except httpx.HTTPError as exc:
                self._skip_unreachable_feed(feed_url, exc)
                return None
            if resp.status_code not in {301, 302, 303, 307, 308}:
                break
            await resp.aclose()
            location = resp.headers.get("location")
            if not location:
                self._skip_feed(feed_url, _REDIRECT_REASON)
                return None
            if redirect_index >= _MAX_REDIRECTS_PER_FEED:
                self._skip_feed(feed_url, _REDIRECT_REASON)
                return None
            current_url = str(httpx.URL(current_url).join(location))
        else:  # pragma: no cover - loop bounds make this unreachable
            return None

        try:
            return await self._read_feed_response(feed_url, resp)
        finally:
            await resp.aclose()

    async def _read_feed_response(self, feed_url: str, resp: httpx.Response) -> Optional[bytes]:
        """The body of a streamed, non-redirect feed response, or None with the feed skipped."""
        if resp.status_code in (404, 410):
            self._skip_feed(
                feed_url,
                f"The site answered HTTP {resp.status_code}, so the feed moved or was removed. "
                "Check the URL, or remove it from this connection's feeds.",
            )
            return None
        if resp.status_code >= 400:
            self._skip_feed(
                feed_url,
                f"The site answered HTTP {resp.status_code}. Lodge tries again on the next "
                "sync. If it keeps failing, check the URL.",
            )
            return None
        try:
            # Decoded within the limit: a compressed feed cannot inflate past it.
            return await aread_bounded_body(resp, _MAX_FEED_BODY_BYTES)
        except BodyTooLargeError:
            self._skip_feed(
                feed_url,
                f"The feed is over the {_MAX_FEED_BODY_BYTES}-byte limit. "
                "Use a smaller feed, or remove it from this connection's feeds.",
            )
            return None
        except httpx.HTTPError as exc:
            self._skip_unreachable_feed(feed_url, exc)
            return None

    def _skip_unreachable_feed(self, feed_url: str, exc: httpx.HTTPError) -> None:
        self._skip_feed(
            feed_url,
            f"Lodge could not reach the site ({type(exc).__name__}). Lodge tries "
            "again on the next sync. If it keeps failing, check the URL.",
        )

    @staticmethod
    async def _parse_feed_bytes(content: bytes) -> Any:
        return await asyncio.to_thread(feedparser.parse, content)
