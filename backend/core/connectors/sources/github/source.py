"""Source implementation for GitHub issues and pull requests."""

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
    parse_retry_after,
    truncate_error_message,
)
from backend.core.connectors.sources.github.config import (
    _DEFAULT_MAX_ISSUES_PER_REPO,
    _DEFAULT_OUTPUT_TABLE_NAME,
    _DEFAULT_TIMEOUT_SECONDS,
    _DEFAULT_USER_AGENT,
    _GITHUB_BASE,
    _MAX_MAX_ISSUES_PER_REPO,
    _MAX_TIMEOUT_SECONDS,
    _MIN_MAX_ISSUES_PER_REPO,
    _MIN_TIMEOUT_SECONDS,
    _PAGE_LIMIT,
    GitHubConfigError,
    _coerce_repos,
)
from backend.core.connectors.sources.github.spec import build_github_spec
from backend.core.connectors.sources.github.stream import GitHubRepoIssuesStream
from backend.core.connectors.sources.http_retry import async_httpx_request_with_retries
from backend.core.connectors.sources.registry import SourceRegistry
from backend.core.connectors.sources.spec import ConfigSpec
from backend.core.connectors.sources.tabular_sync import commit_tabular_table

if TYPE_CHECKING:
    from sqlmodel import Session

logger = logging.getLogger(__name__)

_REPO_KIND = "GitHub repository"
_REPO_REASON = (
    "GitHub says it does not exist or this token cannot see it. "
    "Check the name, or remove it from this connection's repositories."
)


@SourceRegistry.register
class GitHubSource(Source):
    """GitHub issues + pull-requests connector."""

    connector_type: ClassVar[str] = "github"
    OUTPUT_KINDS = ("tables",)
    SCOPE_FIELDS: ClassVar[list[str]] = ["repos"]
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

        token = credentials.get("personal_access_token") if isinstance(credentials, dict) else None
        if not isinstance(token, str) or not token.strip():
            raise GitHubConfigError(
                "GitHub source requires credentials.personal_access_token. "
                "Create one at https://github.com/settings/tokens with "
                "public_repo scope (or repo for private repositories)."
            )
        self._token: str = token.strip()

        self._repos: list[str] = _coerce_repos(config.get("repos"))
        self._include_closed: bool = bool(config.get("include_closed", True))
        self._max_issues_per_repo: int = coerce_int(
            config.get("max_issues_per_repo_per_sync"),
            field="max_issues_per_repo_per_sync",
            default=_DEFAULT_MAX_ISSUES_PER_REPO,
            minimum=_MIN_MAX_ISSUES_PER_REPO,
            maximum=_MAX_MAX_ISSUES_PER_REPO,
            error_class=GitHubConfigError,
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
            error_class=GitHubConfigError,
        )

        self._accumulator: list[dict[str, Any]] = []
        self._pending_state: dict[str, dict[str, Any]] = {}

    def __repr__(self) -> str:
        return (
            f"<GitHubSource repo_count={len(self._repos)} output_table={self._output_table_name!r}>"
        )

    def bind_runtime(self, *, session_factory, connector) -> None:
        from backend.core.connectors.oauth.account_tokens import credential_reader

        self._credential_reader = credential_reader(
            session_factory, connector, self.credentials, self.config
        )

    def _auth_headers(self) -> dict[str, str]:
        token = (
            self._credential_reader()["personal_access_token"]
            if hasattr(self, "_credential_reader")
            else self._token
        )
        return {
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": self._user_agent,
        }

    def check_connection(self) -> tuple[bool, Optional[str]]:
        """Hit /user to validate the PAT."""

        url = f"{_GITHUB_BASE}/user"
        try:
            with httpx.Client(timeout=10.0, headers=self._auth_headers()) as client:
                resp = client.get(url)
        except Exception as exc:
            common = classify_common_errors(exc)
            if common is not None:
                return False, common.message
            return False, truncate_error_message(exc)
        if resp.status_code == 401:
            return False, "GitHub rejected the personal access token (HTTP 401)."
        if resp.status_code == 403:
            return False, (
                "GitHub returned 403 for /user; the token may be "
                "missing required scopes or be a fine-grained token "
                "without account access."
            )
        if resp.status_code == 429:
            return False, "GitHub rate-limited the connection check."
        if resp.status_code >= 400:
            return False, f"GitHub returned HTTP {resp.status_code}."
        return True, None

    def streams(self) -> list[Stream]:
        return [GitHubRepoIssuesStream(source=self, repo=r) for r in self._repos]

    def materialized_source_path(self, stream: Stream) -> Optional[str]:
        del stream
        return f"github:{self._output_table_name}"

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
            source_path=f"github:{self._output_table_name}",
            key_columns=["repo", "number"],
        )
        self._accumulator.clear()
        if not table:
            return {}
        logger.info(
            "github finalize_sync: connector=%s table=%s rows=%d mode=%s",
            connector.id,
            self._output_table_name,
            table["rows"],
            table["mode"],
        )
        return {"github": {"tables": [table]}}

    @classmethod
    def spec(cls) -> ConfigSpec:
        return build_github_spec(cls.connector_type)

    @staticmethod
    def categorize_error(exc: BaseException) -> ConnectorError:
        common = classify_common_errors(exc)
        if common is not None:
            return common
        if isinstance(exc, GitHubConfigError):
            return ConnectorError.from_kind(
                ConnectorErrorKind.CONFIG_INVALID,
                message=truncate_error_message(exc),
            )
        if isinstance(exc, httpx.HTTPStatusError):
            status = exc.response.status_code
            if status == 403:
                if _is_rate_limited(exc.response):
                    return ConnectorError.from_kind(
                        ConnectorErrorKind.RATE_LIMITED,
                        message=truncate_error_message(exc),
                        retry_after=parse_retry_after(exc.response.headers),
                    )
                return ConnectorError.from_kind(
                    ConnectorErrorKind.PERMISSION_DRIFT,
                    message=truncate_error_message(exc),
                )
            return classify_http_status_error(
                exc,
                status_401=ConnectorErrorKind.AUTH_REVOKED,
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

    async def _fetch_issues_page(
        self,
        client: httpx.AsyncClient,
        repo: str,
        since: Optional[str],
        page: int,
    ) -> Optional[list[dict[str, Any]]]:
        """Fetch one page of issues+PRs; None on per-repo failure."""

        url = f"{_GITHUB_BASE}/repos/{repo}/issues"
        state = "all" if self._include_closed else "open"
        params: dict[str, str] = {
            "state": state,
            "sort": "updated",
            "direction": "asc",
            "per_page": str(_PAGE_LIMIT),
            "page": str(page),
        }
        if since:
            params["since"] = since
        resp = await async_httpx_request_with_retries(client, "GET", url, params=params)
        if resp.status_code == 404 or (resp.status_code == 403 and not _is_rate_limited(resp)):
            self._skip_unreadable_repo(repo)
            return None
        resp.raise_for_status()
        body = resp.json()
        if not isinstance(body, list):
            raise ValueError(f"GitHub returned an unexpected issues response for {repo}.")
        return [item for item in body if isinstance(item, dict)]

    def _skip_unreadable_repo(self, repo: str) -> None:
        """Record a repository GitHub will not show this token, and fail if none are readable."""
        self.skipped_items.add(_REPO_KIND, repo, _REPO_REASON)
        self.skipped_items.fail_if_all_skipped(self._repos, GitHubConfigError)


def _is_rate_limited(resp: httpx.Response) -> bool:
    """Whether a 403 is GitHub throttling the token rather than hiding the repository."""
    text = (resp.text or "").lower()
    return "rate limit" in text or "abuse" in text
