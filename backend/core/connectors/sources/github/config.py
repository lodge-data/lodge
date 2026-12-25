"""Configuration helpers for the GitHub source."""

from __future__ import annotations

from typing import Any

_GITHUB_BASE = "https://api.github.com"
_DEFAULT_USER_AGENT = "Mozilla/5.0 (compatible; LodgeGitHubBot/1.0; +https://joinlodge.com)"
_DEFAULT_OUTPUT_TABLE_NAME = "github_issues"
_DEFAULT_TIMEOUT_SECONDS = 30
_MIN_TIMEOUT_SECONDS = 5
_MAX_TIMEOUT_SECONDS = 120
_DEFAULT_MAX_ISSUES_PER_REPO = 500
_MIN_MAX_ISSUES_PER_REPO = 1
_MAX_MAX_ISSUES_PER_REPO = 10_000
_PAGE_LIMIT = 100  # GitHub's max per page for issues
_MAX_REPOS_PER_SOURCE = 20


class GitHubConfigError(ValueError):
    """Operator-supplied config is missing required fields or has a bad shape."""


def _is_valid_repo_slug(value: str) -> bool:
    """``owner/repo`` where each segment is a GitHub identifier."""

    if "/" not in value:
        return False
    parts = value.split("/")
    if len(parts) != 2:
        return False
    owner, repo = parts
    if not (1 <= len(owner) <= 39) or not (1 <= len(repo) <= 100):
        return False
    if not all(c.isalnum() or c in "-._" for c in owner):
        return False
    if owner.startswith("-") or owner.endswith("-"):
        return False
    if not all(c.isalnum() or c in "-._" for c in repo):
        return False
    return True


def _coerce_repos(value: Any) -> list[str]:
    if not isinstance(value, list) or not value:
        raise GitHubConfigError("config.repos must be a non-empty list of 'owner/repo' strings.")
    cleaned: list[str] = []
    for entry in value:
        if not isinstance(entry, str):
            raise GitHubConfigError(f"config.repos contains non-string entry: {entry!r}")
        stripped = entry.strip()
        if not stripped:
            continue
        if not _is_valid_repo_slug(stripped):
            raise GitHubConfigError(
                f"config.repos entry {entry!r} is not a valid 'owner/repo' slug."
            )
        if stripped not in cleaned:
            cleaned.append(stripped)
    if not cleaned:
        raise GitHubConfigError("config.repos must contain at least one slug.")
    if len(cleaned) > _MAX_REPOS_PER_SOURCE:
        raise GitHubConfigError(
            f"config.repos has {len(cleaned)} entries; max {_MAX_REPOS_PER_SOURCE} per connector."
        )
    return cleaned
