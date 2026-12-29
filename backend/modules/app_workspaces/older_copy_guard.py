"""Refuse a save that quietly puts back an older copy of an app's files.

``expected_revision`` stops a writer who read an old revision. It cannot stop a
script that reads the current revision and then uploads its own stale folder:
the number is right and the files are old. That deleted a tab from a live app
twice in two days.

The files give it away. A whole file sent over the API that equals an earlier
revision of itself, and not the current one, undoes every edit made since. The
save is refused with what it would undo, and goes through when the caller says
undoing is the point. Patches are not checked: a hunk must match the current
text, so it cannot carry an old copy.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence

from sqlmodel import Session, col, select

from backend.models.assets.versions import AssetVersion
from backend.models.workspaces.app import AppWorkspace
from backend.modules.assets import AssetKind

#: How many earlier revisions a file is compared with.
_REVISIONS_CHECKED = 50
#: Paths compared per query, well under PostgreSQL's limit on selected columns.
_PATHS_PER_QUERY = 200
_PATHS_NAMED = 5


class AppWorkspaceOlderCopy(ValueError):
    """The save would put back files as they were before someone else's edits."""


def refuse_older_copies(
    session: Session,
    workspace: AppWorkspace,
    *,
    after: dict[str, str],
    sent_whole: Collection[str],
    deleted: Sequence[str],
) -> None:
    current = workspace.source_files
    paths = sorted(p for p in sent_whole if p in current and after.get(p, current[p]) != current[p])
    older = _older_revisions(session, workspace, {path: after[path] for path in paths})
    if not older:
        return
    named = [f"{path} (as of revision {revision})" for path, revision in older.items()]
    removed = f" It also deletes {_listed(list(deleted))}." if deleted else ""
    raise AppWorkspaceOlderCopy(
        f"This save puts back an older copy of {_listed(named)}, undoing the edits made since; "
        f"the app is at revision {workspace.revision}.{removed} Nothing was written. Your copy of "
        "the app is probably out of date: read the current source, make your change on top of it, "
        "and send only the files you changed. If undoing those edits is what the person asked "
        "for, send restore_older_files: true."
    )


def _older_revisions(
    session: Session, workspace: AppWorkspace, files: dict[str, str]
) -> dict[str, int]:
    """The newest earlier revision each file's new text is identical to."""

    found: dict[str, int] = {}
    paths = list(files)
    source = col(AssetVersion.snapshot)["source_files"]
    for start in range(0, len(paths), _PATHS_PER_QUERY):
        chunk = paths[start : start + _PATHS_PER_QUERY]
        rows = session.execute(
            select(  # type: ignore[call-overload]
                col(AssetVersion.snapshot)["revision"].as_integer(),
                *(source[path].as_string() == files[path] for path in chunk),
            )
            .where(
                col(AssetVersion.asset_kind) == AssetKind.APP_WORKSPACE.value,
                col(AssetVersion.asset_id) == workspace.id,
            )
            .order_by(col(AssetVersion.version_number).desc())
            .limit(_REVISIONS_CHECKED)
        ).all()
        for revision, *same in rows:
            for path, matches in zip(chunk, same, strict=True):
                if matches and path not in found:
                    found[path] = revision
    return found


def _listed(items: list[str]) -> str:
    extra = len(items) - _PATHS_NAMED
    return ", ".join(items[:_PATHS_NAMED]) + (f" and {extra} more" if extra > 0 else "")


__all__ = ["AppWorkspaceOlderCopy", "refuse_older_copies"]
