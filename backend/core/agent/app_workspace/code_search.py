"""Filesystem-shaped search over a saved React app workspace."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Iterator

import regex

from backend.models.workspaces.app import AppWorkspace


@dataclass(frozen=True)
class CodeMatch:
    path: str
    line_number: int
    line: str


def list_tree(workspace: AppWorkspace) -> list[dict[str, str]]:
    """Return the complete canonical tree in stable path order."""

    entries = [
        {"path": path, "kind": "directory"}
        for path in workspace.source_directories
    ]
    entries.extend(
        {"path": path, "kind": "file"}
        for path in workspace.source_files
    )
    return sorted(entries, key=lambda entry: (entry["path"].casefold(), entry["path"]))


def _iter_code_matches(
    workspace: AppWorkspace,
    *,
    pattern: str,
    path_pattern: str | None = None,
    case_sensitive: bool = False,
) -> Iterator[CodeMatch]:

    if not pattern:
        raise ValueError("pattern is required")
    if len(pattern) > 1_000:
        raise ValueError("pattern must be at most 1000 characters")
    flags = 0 if case_sensitive else regex.IGNORECASE
    try:
        expression = regex.compile(pattern, flags)
        path_expression = regex.compile(path_pattern, flags) if path_pattern else None
    except regex.error as exc:
        raise ValueError(f"invalid regular expression: {exc}") from exc
    for path, content in sorted(workspace.source_files.items()):
        try:
            if path_expression is not None and path_expression.search(path, timeout=0.05) is None:
                continue
            for line_number, line in enumerate(content.splitlines(), start=1):
                if expression.search(line, timeout=0.05) is not None:
                    yield CodeMatch(path=path, line_number=line_number, line=line)
        except TimeoutError as exc:
            raise ValueError("regular expression exceeded the search time limit") from exc


def grep_workspace(
    workspace: AppWorkspace,
    *,
    pattern: str,
    path_pattern: str | None = None,
    case_sensitive: bool = False,
) -> list[CodeMatch]:
    """Search every matching UTF-8 source file with regular-expression semantics."""

    return list(
        _iter_code_matches(
            workspace,
            pattern=pattern,
            path_pattern=path_pattern,
            case_sensitive=case_sensitive,
        )
    )


def query_code(workspace: AppWorkspace, action: str, tool_input: dict[str, Any]) -> dict[str, Any]:
    """Execute one paginated tree/search query for the agent tool."""

    offset = int(tool_input.get("offset") or 0)
    limit = int(tool_input.get("limit") or 100)
    if offset < 0 or limit < 1 or limit > 100:
        raise ValueError("offset must be non-negative and limit must be 1-100")
    if action == "list_tree":
        values: list[Any] = list_tree(workspace)
        collection = "entries"
    elif action == "grep":
        page: list[dict[str, Any]] = []
        total = 0
        for match in _iter_code_matches(
            workspace,
            pattern=str(tool_input.get("pattern") or ""),
            path_pattern=(
                str(tool_input["path_pattern"])
                if tool_input.get("path_pattern") is not None
                else None
            ),
            case_sensitive=bool(tool_input.get("case_sensitive", False)),
        ):
            if offset <= total < offset + limit:
                page.append(asdict(match))
            total += 1
        next_offset = offset + len(page)
        return {
            "workspace_id": str(workspace.id),
            "revision": workspace.revision,
            "matches": page,
            "total": total,
            "has_more": next_offset < total,
            "next_offset": next_offset if next_offset < total else None,
        }
    else:
        raise ValueError(f"unknown code query: {action!r}")
    page = values[offset : offset + limit]
    next_offset = offset + len(page)
    return {
        "workspace_id": str(workspace.id),
        "revision": workspace.revision,
        collection: page,
        "total": len(values),
        "has_more": next_offset < len(values),
        "next_offset": next_offset if next_offset < len(values) else None,
    }


__all__ = ["CodeMatch", "grep_workspace", "list_tree", "query_code"]
