"""GitHub issues + PRs connector source.

Compatibility facade for the GitHub implementation. Importing this module
preserves the ``SourceRegistry`` side effect and the helper symbols used by
existing tests and callers.
"""

from __future__ import annotations

import httpx

from backend.core.connectors.sources.github.config import (
    _DEFAULT_MAX_ISSUES_PER_REPO,
    _DEFAULT_OUTPUT_TABLE_NAME,
    _DEFAULT_TIMEOUT_SECONDS,
    _DEFAULT_USER_AGENT,
    _GITHUB_BASE,
    _MAX_MAX_ISSUES_PER_REPO,
    _MAX_REPOS_PER_SOURCE,
    _MAX_TIMEOUT_SECONDS,
    _MIN_MAX_ISSUES_PER_REPO,
    _MIN_TIMEOUT_SECONDS,
    _PAGE_LIMIT,
    GitHubConfigError,
    _coerce_repos,
    _is_valid_repo_slug,
)
from backend.core.connectors.sources.github.records import (
    _extract_assignees,
    _extract_labels,
    _row_from_issue,
    _stringify,
)
from backend.core.connectors.sources.github.source import GitHubSource
from backend.core.connectors.sources.github.spec import build_github_spec
from backend.core.connectors.sources.github.stream import GitHubRepoIssuesStream

__all__ = [
    "GitHubConfigError",
    "GitHubRepoIssuesStream",
    "GitHubSource",
    "build_github_spec",
    "httpx",
    "_DEFAULT_MAX_ISSUES_PER_REPO",
    "_DEFAULT_OUTPUT_TABLE_NAME",
    "_DEFAULT_TIMEOUT_SECONDS",
    "_DEFAULT_USER_AGENT",
    "_GITHUB_BASE",
    "_MAX_MAX_ISSUES_PER_REPO",
    "_MAX_REPOS_PER_SOURCE",
    "_MAX_TIMEOUT_SECONDS",
    "_MIN_MAX_ISSUES_PER_REPO",
    "_MIN_TIMEOUT_SECONDS",
    "_PAGE_LIMIT",
    "_coerce_repos",
    "_extract_assignees",
    "_extract_labels",
    "_is_valid_repo_slug",
    "_row_from_issue",
    "_stringify",
]
