"""Reddit (public JSON) connector source.

Polls Reddit's anonymous JSON endpoints (``reddit.com/r/<sub>/<sort>.json``)
and materializes the configured subreddit rankings into a single DataTable.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, AsyncIterator, Callable, ClassVar, Optional

import httpx

from backend.core.connectors.sources.base import (
    Source,
    SourceOutputKind,
    StateMode,
    Stream,
    StreamRecord,
    SyncMode,
)
from backend.core.connectors.sources.config_coerce import coerce_int
from backend.core.connectors.sources.errors import (
    ConnectorError,
    ConnectorErrorKind,
    classify_common_errors,
    classify_http_status_error,
    truncate_error_message,
)
from backend.core.connectors.sources.http_retry import async_httpx_request_with_retries
from backend.core.connectors.sources.reddit.config import (
    _DEFAULT_MAX_POSTS_PER_SUBREDDIT,
    _DEFAULT_OUTPUT_TABLE_NAME,
    _DEFAULT_TIMEOUT_SECONDS,
    _DEFAULT_USER_AGENT,
    _MAX_MAX_POSTS_PER_SUBREDDIT,
    _MAX_TIMEOUT_SECONDS,
    _MIN_MAX_POSTS_PER_SUBREDDIT,
    _MIN_TIMEOUT_SECONDS,
    _PAGE_LIMIT,
    _REDDIT_BASE,
    RedditConfigError,
    _coerce_bool,
    _coerce_sort,
    _coerce_subreddits,
    _coerce_top_window,
    _is_valid_subreddit,
)
from backend.core.connectors.sources.reddit.records import _row_from_post, _unix_to_iso
from backend.core.connectors.sources.reddit.spec import reddit_config_spec
from backend.core.connectors.sources.registry import SourceRegistry
from backend.core.connectors.sources.spec import ConfigSpec
from backend.core.connectors.sources.tabular_sync import commit_tabular_table

if TYPE_CHECKING:
    from sqlmodel import Session

logger = logging.getLogger(__name__)

_SUBREDDIT_KIND = "subreddit"
_SUBREDDIT_REASON = (
    "Reddit says it does not exist or is private, quarantined, or banned. "
    "Check the name, or remove it from this connection's subreddits."
)


@SourceRegistry.register
class RedditSource(Source):
    """Reddit anonymous-JSON connector."""

    connector_type: ClassVar[str] = "reddit"
    OUTPUT_KINDS = ("tables",)
    SCOPE_FIELDS: ClassVar[list[str]] = ["subreddits", "sort"]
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
        self._subreddits: list[str] = _coerce_subreddits(config.get("subreddits"))
        self._sort: str = _coerce_sort(config.get("sort"))
        self._top_window: str = _coerce_top_window(config.get("top_window"))
        self._max_posts_per_subreddit: int = coerce_int(
            config.get("max_posts_per_subreddit_per_sync"),
            field="max_posts_per_subreddit_per_sync",
            default=_DEFAULT_MAX_POSTS_PER_SUBREDDIT,
            minimum=_MIN_MAX_POSTS_PER_SUBREDDIT,
            maximum=_MAX_MAX_POSTS_PER_SUBREDDIT,
            error_class=RedditConfigError,
        )
        self._include_nsfw: bool = _coerce_bool(
            config.get("include_nsfw"),
            field_name="include_nsfw",
            default=False,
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
            error_class=RedditConfigError,
        )

        self._accumulator: list[dict[str, Any]] = []
        self._fetch_errors_by_subreddit: dict[str, str] = {}
        self._fetch_status_by_subreddit: dict[str, str] = {}

    def __repr__(self) -> str:
        return (
            f"<RedditSource sub_count={len(self._subreddits)} sort={self._sort!r} "
            f"output_table={self._output_table_name!r}>"
        )

    def check_connection(self) -> tuple[bool, Optional[str]]:
        """Probe the first subreddit's chosen-sort endpoint at limit=1."""

        if not self._subreddits:
            return True, None
        first = self._subreddits[0]
        url = f"{_REDDIT_BASE}/r/{first}/{self._sort}.json"
        params = {"limit": "1"}
        if self._sort in ("top", "controversial"):
            params["t"] = self._top_window
        try:
            with httpx.Client(timeout=10.0, headers={"User-Agent": self._user_agent}) as client:
                resp = client.get(url, params=params)
        except Exception as exc:
            common = classify_common_errors(exc)
            if common is not None:
                return False, common.message
            return False, truncate_error_message(exc)
        if resp.status_code == 403:
            return False, (
                f"Reddit returned 403 for /r/{first}; subreddit may be "
                "private, quarantined, or banned for anonymous access."
            )
        if resp.status_code == 404:
            return False, f"Subreddit /r/{first} does not exist."
        if resp.status_code == 429:
            return False, "Reddit rate-limited the connection check."
        if resp.status_code >= 400:
            return False, f"Reddit returned HTTP {resp.status_code}."
        try:
            body = resp.json()
        except ValueError:
            return False, "Reddit returned non-JSON body."
        data = body.get("data") if isinstance(body, dict) else None
        if not isinstance(data, dict) or "children" not in data:
            return False, "Reddit response missing 'data.children' field."
        return True, None

    def streams(self) -> list[Stream]:
        return [RedditSubredditStream(source=self, subreddit=s) for s in self._subreddits]

    def materialized_source_path(self, stream: Stream) -> Optional[str]:
        del stream
        return f"reddit:{self._output_table_name}"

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
            source_path=f"reddit:{self._output_table_name}",
            key_columns=["subreddit", "post_id"],
        )
        self._accumulator.clear()
        if not table:
            return {}
        logger.info(
            "reddit finalize_sync: connector=%s table=%s rows=%d mode=%s",
            connector.id,
            self._output_table_name,
            table["rows"],
            table["mode"],
        )
        return {"reddit": {"tables": [table]}}

    @classmethod
    def spec(cls) -> ConfigSpec:
        return reddit_config_spec(cls.connector_type)

    @staticmethod
    def categorize_error(exc: BaseException) -> ConnectorError:
        common = classify_common_errors(exc)
        if common is not None:
            return common
        if isinstance(exc, RedditConfigError):
            return ConnectorError.from_kind(
                ConnectorErrorKind.CONFIG_INVALID,
                message=truncate_error_message(exc),
            )
        if isinstance(exc, httpx.HTTPStatusError):
            return classify_http_status_error(
                exc,
                status_403=ConnectorErrorKind.PERMISSION_DRIFT,
                status_404=ConnectorErrorKind.CONFIG_INVALID,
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

    async def _fetch_listing_page(
        self,
        client: httpx.AsyncClient,
        subreddit: str,
        after: Optional[str],
    ) -> Optional[dict[str, Any]]:
        """Fetch one page of a subreddit's listing; None on per-sub failure."""

        url = f"{_REDDIT_BASE}/r/{subreddit}/{self._sort}.json"
        params: dict[str, str] = {"limit": str(_PAGE_LIMIT)}
        if self._sort in ("top", "controversial"):
            params["t"] = self._top_window
        if after:
            params["after"] = after
        try:
            resp = await async_httpx_request_with_retries(client, "GET", url, params=params)
        except httpx.HTTPError as exc:
            message = (
                f"Reddit listing fetch failed for /r/{subreddit}: {truncate_error_message(exc)}"
            )
            self._fetch_errors_by_subreddit[subreddit] = message
            self._fetch_status_by_subreddit[subreddit] = "error"
            logger.warning(
                "reddit: listing fetch failed sub=%s error=%s",
                subreddit,
                truncate_error_message(exc),
            )
            return None
        if resp.status_code in (403, 404):
            self._skip_unreadable_subreddit(subreddit)
            message = (
                f"Reddit returned HTTP {resp.status_code} for /r/{subreddit}; skipping subreddit"
            )
            self._fetch_errors_by_subreddit[subreddit] = message
            self._fetch_status_by_subreddit[subreddit] = "skipped"
            logger.warning(
                "reddit: /r/%s returned HTTP %d; skipping subreddit",
                subreddit,
                resp.status_code,
            )
            return None
        if resp.status_code >= 400:
            message = f"Reddit returned HTTP {resp.status_code} for /r/{subreddit}"
            self._fetch_errors_by_subreddit[subreddit] = message
            self._fetch_status_by_subreddit[subreddit] = "error"
            logger.warning("reddit: /r/%s returned HTTP %d", subreddit, resp.status_code)
            return None
        try:
            body = resp.json()
        except ValueError:
            self._fetch_errors_by_subreddit[subreddit] = (
                f"Reddit returned non-JSON body for /r/{subreddit}"
            )
            self._fetch_status_by_subreddit[subreddit] = "error"
            return None
        self._fetch_errors_by_subreddit.pop(subreddit, None)
        self._fetch_status_by_subreddit.pop(subreddit, None)
        return body if isinstance(body, dict) else None

    def _skip_unreadable_subreddit(self, subreddit: str) -> None:
        """Record a subreddit Reddit will not show, and fail if none are readable.

        Other per-subreddit failures (an outage, a bad page) stay error
        records: they count as failed items and the other subreddits sync.
        """
        self.skipped_items.add(_SUBREDDIT_KIND, subreddit, _SUBREDDIT_REASON)
        self.skipped_items.fail_if_all_skipped(self._subreddits, RedditConfigError)

    def consume_fetch_issue(self, subreddit: str) -> tuple[str, str]:
        status = self._fetch_status_by_subreddit.pop(subreddit, "error")
        message = self._fetch_errors_by_subreddit.pop(
            subreddit,
            f"Reddit returned no listing rows for /r/{subreddit}",
        )
        return status, message


class RedditSubredditStream(Stream):
    """One stream per configured subreddit."""

    state_mode: ClassVar[StateMode] = "internal"
    cursor_field: ClassVar[Optional[str]] = None
    emit_documents: ClassVar[bool] = False

    def __init__(self, *, source: RedditSource, subreddit: str) -> None:
        self._source = source
        self._subreddit = subreddit
        self.name = subreddit  # type: ignore[misc]
        self.primary_key = ["subreddit", "post_id"]  # type: ignore[misc]

    async def read_records(
        self,
        sync_mode: SyncMode,
        stream_state: Optional[dict[str, Any]] = None,
    ) -> AsyncIterator[StreamRecord]:
        del sync_mode, stream_state
        async with httpx.AsyncClient(
            timeout=self._source._timeout_seconds,
            headers={"User-Agent": self._source._user_agent},
            follow_redirects=True,
        ) as client:
            emitted = 0
            after: Optional[str] = None
            rank_offset = 0
            synced_at = datetime.now(timezone.utc).isoformat()

            while emitted < self._source._max_posts_per_subreddit:
                body = await self._source._fetch_listing_page(client, self._subreddit, after)
                if body is None:
                    status, message = self._source.consume_fetch_issue(self._subreddit)
                    yield StreamRecord(
                        data={
                            "status": status,
                            "error": message if status == "error" else None,
                            "skip_reason": message if status == "skipped" else None,
                            "subreddit": self._subreddit,
                            "sort": self._source._sort,
                        },
                        file_info=None,
                    )
                    return
                data = body.get("data")
                if not isinstance(data, dict):
                    yield StreamRecord(
                        data={
                            "status": "error",
                            "error": (
                                f"Reddit response for /r/{self._subreddit} missing data object"
                            ),
                            "subreddit": self._subreddit,
                            "sort": self._source._sort,
                        },
                        file_info=None,
                    )
                    return
                children = data.get("children")
                if not isinstance(children, list) or not children:
                    return

                for child in children:
                    if emitted >= self._source._max_posts_per_subreddit:
                        break
                    if not isinstance(child, dict):
                        continue
                    if child.get("kind") != "t3":
                        continue
                    post = child.get("data")
                    if not isinstance(post, dict):
                        continue
                    if not self._source._include_nsfw and bool(post.get("over_18", False)):
                        continue
                    rank_offset += 1
                    row = _row_from_post(
                        subreddit=self._subreddit,
                        sort=self._source._sort,
                        rank=rank_offset,
                        post=post,
                        synced_at=synced_at,
                    )
                    if row is None:
                        continue
                    self._source._accumulator.append(row)
                    emitted += 1
                    yield StreamRecord(data=row, file_info=None)

                next_after = data.get("after")
                if not isinstance(next_after, str) or not next_after:
                    break
                after = next_after


__all__ = [
    "RedditConfigError",
    "RedditSource",
    "RedditSubredditStream",
    "_is_valid_subreddit",
    "_row_from_post",
    "_unix_to_iso",
]
