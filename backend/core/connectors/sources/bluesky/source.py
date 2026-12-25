"""Source implementation for public Bluesky author feeds."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, Callable, ClassVar, Optional

import httpx

from backend.core.connectors.sources.base import Source, SourceOutputKind, Stream
from backend.core.connectors.sources.bluesky.config import (
    _BSKY_BASE,
    _DEFAULT_INITIAL_LOOKBACK_DAYS,
    _DEFAULT_MAX_POSTS_PER_HANDLE,
    _DEFAULT_OUTPUT_TABLE_NAME,
    _DEFAULT_TIMEOUT_SECONDS,
    _DEFAULT_USER_AGENT,
    _GET_AUTHOR_FEED,
    _MAX_INITIAL_LOOKBACK_DAYS,
    _MAX_MAX_POSTS_PER_HANDLE,
    _MAX_TIMEOUT_SECONDS,
    _MIN_INITIAL_LOOKBACK_DAYS,
    _MIN_MAX_POSTS_PER_HANDLE,
    _MIN_TIMEOUT_SECONDS,
    _PAGE_LIMIT,
    BlueskyConfigError,
    _coerce_handles,
)
from backend.core.connectors.sources.bluesky.spec import build_bluesky_spec
from backend.core.connectors.sources.bluesky.stream import BlueskyAuthorFeedStream
from backend.core.connectors.sources.config_coerce import coerce_int
from backend.core.connectors.sources.errors import (
    ConnectorError,
    ConnectorErrorKind,
    classify_common_errors,
    classify_http_status_error,
    truncate_error_message,
)
from backend.core.connectors.sources.http_retry import async_httpx_request_with_retries
from backend.core.connectors.sources.registry import SourceRegistry
from backend.core.connectors.sources.spec import ConfigSpec
from backend.core.connectors.sources.tabular_sync import commit_tabular_table

if TYPE_CHECKING:
    from sqlmodel import Session

logger = logging.getLogger(__name__)

_HANDLE_KIND = "Bluesky handle"
_HANDLE_REASON = (
    "Bluesky has no profile for this handle, so the account may be deleted or renamed. "
    "Check the handle, or remove it from this connection's handles."
)


@SourceRegistry.register
class BlueskySource(Source):
    """Bluesky author-feed connector (public AppView, no auth required)."""

    connector_type: ClassVar[str] = "bluesky"
    OUTPUT_KINDS = ("tables",)
    SCOPE_FIELDS: ClassVar[list[str]] = ["handles"]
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
        self._handles: list[str] = _coerce_handles(config.get("handles"))
        self._max_posts_per_handle: int = coerce_int(
            config.get("max_posts_per_handle_per_sync"),
            field="max_posts_per_handle_per_sync",
            default=_DEFAULT_MAX_POSTS_PER_HANDLE,
            minimum=_MIN_MAX_POSTS_PER_HANDLE,
            maximum=_MAX_MAX_POSTS_PER_HANDLE,
            error_class=BlueskyConfigError,
        )
        self._initial_lookback_days: int = coerce_int(
            config.get("initial_lookback_days"),
            field="initial_lookback_days",
            default=_DEFAULT_INITIAL_LOOKBACK_DAYS,
            minimum=_MIN_INITIAL_LOOKBACK_DAYS,
            maximum=_MAX_INITIAL_LOOKBACK_DAYS,
            error_class=BlueskyConfigError,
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
            error_class=BlueskyConfigError,
        )

        self._accumulator: list[dict[str, Any]] = []
        self._pending_state: dict[str, dict[str, Any]] = {}

    def __repr__(self) -> str:
        return (
            f"<BlueskySource handle_count={len(self._handles)} "
            f"output_table={self._output_table_name!r}>"
        )

    def check_connection(self) -> tuple[bool, Optional[str]]:
        """Probe the first configured handle's author feed (limit=1)."""

        if not self._handles:
            return True, None
        first = self._handles[0]
        url = f"{_BSKY_BASE}/{_GET_AUTHOR_FEED}"
        params = {"actor": first, "limit": "1"}
        try:
            with httpx.Client(timeout=10.0, headers={"User-Agent": self._user_agent}) as client:
                resp = client.get(url, params=params)
        except Exception as exc:
            common = classify_common_errors(exc)
            if common is not None:
                return False, common.message
            return False, truncate_error_message(exc)
        if resp.status_code == 400:
            return False, (
                f"Bluesky AppView returned 400 for handle={first!r}; check "
                "the spelling (handles are case-sensitive on the wire and "
                "must be DNS-resolvable identities)."
            )
        if resp.status_code == 429:
            return False, "Bluesky AppView rate-limited the connection check."
        if resp.status_code >= 400:
            return False, f"Bluesky AppView returned HTTP {resp.status_code}."
        try:
            body = resp.json()
        except ValueError:
            return False, "Bluesky AppView returned non-JSON body."
        if not isinstance(body, dict) or "feed" not in body:
            return False, "Bluesky AppView response missing 'feed' field."
        return True, None

    def streams(self) -> list[Stream]:
        return [BlueskyAuthorFeedStream(source=self, handle=h) for h in self._handles]

    def materialized_source_path(self, stream: Stream) -> Optional[str]:
        del stream
        return f"bluesky:{self._output_table_name}"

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
            source_path=f"bluesky:{self._output_table_name}",
            key_columns=["handle", "post_uri"],
        )
        self._accumulator.clear()
        if not table:
            return {}
        logger.info(
            "bluesky finalize_sync: connector=%s table=%s rows=%d mode=%s",
            connector.id,
            self._output_table_name,
            table["rows"],
            table["mode"],
        )
        return {"bluesky": {"tables": [table]}}

    @classmethod
    def spec(cls) -> ConfigSpec:
        return build_bluesky_spec(cls.connector_type)

    @staticmethod
    def categorize_error(exc: BaseException) -> ConnectorError:
        common = classify_common_errors(exc)
        if common is not None:
            return common
        if isinstance(exc, BlueskyConfigError):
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

    async def _fetch_feed_page(
        self,
        client: httpx.AsyncClient,
        handle: str,
        cursor: Optional[str],
    ) -> Optional[dict[str, Any]]:
        """Fetch one page of an author's feed; return None when the handle has no profile."""

        url = f"{_BSKY_BASE}/{_GET_AUTHOR_FEED}"
        params: dict[str, str] = {"actor": handle, "limit": str(_PAGE_LIMIT)}
        if cursor:
            params["cursor"] = cursor
        resp = await async_httpx_request_with_retries(client, "GET", url, params=params)
        if _is_unknown_profile(resp):
            self._skip_unknown_handle(handle)
            return None
        resp.raise_for_status()
        body = resp.json()
        if not isinstance(body, dict):
            raise ValueError(f"Bluesky returned an unexpected feed for {handle}.")
        return body

    def _skip_unknown_handle(self, handle: str) -> None:
        """Record a handle Bluesky has no profile for, and fail if none are readable."""
        self.skipped_items.add(_HANDLE_KIND, handle, _HANDLE_REASON)
        self.skipped_items.fail_if_all_skipped(self._handles, BlueskyConfigError)


def _is_unknown_profile(resp: httpx.Response) -> bool:
    """Whether Bluesky answered that no profile exists for the handle.

    Bluesky answers HTTP 400 for every bad request, such as a stale cursor, so
    the status alone does not say the handle is missing. Its message does.
    """
    if resp.status_code != 400:
        return False
    try:
        message = resp.json().get("message")
    except (ValueError, AttributeError):
        return False
    return isinstance(message, str) and "profile not found" in message.lower()
