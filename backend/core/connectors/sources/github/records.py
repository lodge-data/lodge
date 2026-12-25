"""GitHub issue row normalization."""

from __future__ import annotations

from typing import Any, Optional


def _stringify(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, str):
        stripped = value.strip()
        return stripped or None
    return str(value)


def _extract_labels(value: Any) -> Optional[str]:
    """Comma-join issue labels (each is ``{"name": ...}``)."""

    if not isinstance(value, list):
        return None
    names: list[str] = []
    for label in value:
        if isinstance(label, dict):
            name = label.get("name")
            if isinstance(name, str) and name.strip():
                names.append(name.strip())
        elif isinstance(label, str):
            stripped = label.strip()
            if stripped:
                names.append(stripped)
    return ", ".join(names) if names else None


def _extract_assignees(value: Any) -> Optional[str]:
    """Comma-join assignee logins (each is ``{"login": ...}``)."""

    if not isinstance(value, list):
        return None
    logins: list[str] = []
    for user in value:
        if isinstance(user, dict):
            login = user.get("login")
            if isinstance(login, str) and login.strip():
                logins.append(login.strip())
    return ", ".join(logins) if logins else None


def _row_from_issue(
    *,
    repo: str,
    issue: dict[str, Any],
    synced_at: str,
) -> Optional[dict[str, Any]]:
    number = issue.get("number")
    if not isinstance(number, int):
        return None
    user = issue.get("user")
    author = user.get("login") if isinstance(user, dict) else None
    is_pr = "pull_request" in issue and issue["pull_request"] is not None
    pr_block = issue.get("pull_request") if is_pr else None
    merged_at = pr_block.get("merged_at") if isinstance(pr_block, dict) else None
    return {
        "repo": repo,
        "number": number,
        "is_pull_request": is_pr,
        "title": _stringify(issue.get("title")),
        "state": _stringify(issue.get("state")),
        "author": _stringify(author),
        "body": _stringify(issue.get("body")),
        "comments_count": issue.get("comments"),
        "labels": _extract_labels(issue.get("labels")),
        "assignees": _extract_assignees(issue.get("assignees")),
        "created_at": _stringify(issue.get("created_at")),
        "updated_at": _stringify(issue.get("updated_at")),
        "closed_at": _stringify(issue.get("closed_at")),
        "merged_at": _stringify(merged_at),
        "html_url": _stringify(issue.get("html_url")),
        "synced_at": synced_at,
    }
