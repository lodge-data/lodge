"""Library structure changes, applied by the ``lodge_library_*`` database functions.

The functions own the invariants: every asset in exactly one folder, folder
requirements carried as ``folder`` contributions, trash and restore, and the
folder visibility summary. This module is their typed entry point. Callers check
capabilities and that the caller can see every named item before calling.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.auth.base import AuthUser
from backend.modules.library.authorization import authorize_call

FOLDER = "folder"
SHORTCUT = "shortcut"


class LibraryError(Exception):
    """A library change the database refused, with the HTTP status it maps to."""

    def __init__(self, message: str, status_code: int) -> None:
        super().__init__(message)
        self.status_code = status_code


_STATE_STATUS = {
    "42704": 404,  # not found
    "23514": 409,  # structural conflict, such as a folder moved into itself
    "22023": 422,  # invalid argument
    "22001": 422,
    "42501": 403,
    "54000": 413,
}


#: How long a person's library change waits for the project's other writers.
#: Trash, restore and delete-forever take the project's access lock, which a
#: data load also holds while it writes. Waiting without limit left the request
#: hanging with no message behind a load that could run for hours.
LIBRARY_LOCK_WAIT = "15s"
LOCK_NOT_AVAILABLE = "55P03"
BUSY_MESSAGE = (
    "Another change in this project, such as a data load, is using it right now. "
    "Nothing was changed. Try again in a minute."
)


#: The project's access lock: library edits and data loads both take it.
_PROJECT_LOCK = "SELECT pg_advisory_xact_lock(hashtextextended(CAST(:project AS text),1963))"


@contextmanager
def _bounded_lock_wait(session: Session) -> Iterator[None]:
    """Give up a lock wait after ``LIBRARY_LOCK_WAIT`` for one statement.

    The setting is transaction-local and restored afterwards, also when the
    caller's code raises after the statement, so the rest of the transaction
    keeps its own lock behaviour. A statement the database refused aborts the
    transaction, which discards the setting on its own.
    """

    previous = session.execute(text("SELECT current_setting('lock_timeout')")).scalar_one()
    _set_lock_timeout(session, LIBRARY_LOCK_WAIT)
    try:
        yield
    except DBAPIError:
        # The statement failed in the database: the transaction is aborted,
        # takes the setting with it, and accepts nothing but a rollback.
        raise
    except BaseException:
        _set_lock_timeout(session, previous)
        raise
    _set_lock_timeout(session, previous)


def _set_lock_timeout(session: Session, value: str) -> None:
    session.execute(text("SELECT set_config('lock_timeout', :wait, true)"), {"wait": value})


def lock_project_library(session: Session, project_id: uuid.UUID) -> None:
    """Take the project's access lock for a person's library edit, or refuse busy.

    The same bounded wait as the library functions: a person renaming or
    undoing behind a long data load gets ``BUSY_MESSAGE`` instead of a hang.
    """

    _execute(session, _PROJECT_LOCK, {"project": str(project_id)}, bounded=True)


def wait_for_project_library(session: Session, project_id: uuid.UUID) -> None:
    """Take the project's access lock for background work, waiting as long as it takes.

    A copy or template job is not a person waiting on a page: it should finish
    behind a long data load, not fail busy. The lock is transaction-scoped and
    reentrant, so the job's library calls that follow find it already held and
    their bounded wait never starts.
    """

    session.execute(text(_PROJECT_LOCK), {"project": str(project_id)})


def _call(
    session: Session, statement: str, params: dict[str, Any], *, actor: AuthUser | None = None
) -> Any:
    if actor is not None:
        function = statement.split("lodge_library_", 1)[1].split("(", 1)[0]
        authorize_call(session, actor, function, params)
    # A person's change waits a bounded time; maintenance (no actor) waits, and
    # background jobs take the lock first with wait_for_project_library.
    return _execute(session, statement, params, bounded=actor is not None)


def _execute(session: Session, statement: str, params: dict[str, Any], *, bounded: bool) -> Any:
    """Run one library statement, translating the database's refusals."""

    try:
        if not bounded:
            return session.execute(text(statement), params).scalar_one()
        with _bounded_lock_wait(session):
            return session.execute(text(statement), params).scalar_one()
    except DBAPIError as exc:
        code = getattr(exc.orig, "pgcode", None)
        diag = getattr(getattr(exc.orig, "diag", None), "message_primary", None)
        if code == LOCK_NOT_AVAILABLE:
            # A lock wait that ran out, or a function's own "busy, retry" refusal.
            if diag and not diag.startswith("canceling statement"):
                raise LibraryError(diag, 409) from exc
            raise LibraryError(BUSY_MESSAGE, 409) from exc
        if code in _STATE_STATUS:
            raise LibraryError(diag or "Library change refused", _STATE_STATUS[code]) from exc
        if code and code.startswith("23"):
            raise LibraryError("Library change refused", 409) from exc
        raise


@dataclass(frozen=True)
class ItemRef:
    """One library item: a folder, a shortcut, or an asset of some kind."""

    type: str
    id: uuid.UUID

    def as_json(self) -> dict[str, str]:
        return {"type": self.type, "id": str(self.id)}


def _items(items: Sequence[ItemRef]) -> str:
    return json.dumps([item.as_json() for item in items])


@dataclass(frozen=True)
class MovedItem:
    type: str
    id: uuid.UUID
    from_folder_id: uuid.UUID


@dataclass(frozen=True)
class AccessTransition:
    """Items whose folder-sourced requirement changes from one to another."""

    count: int
    from_scopes: list[dict[str, Any]]
    from_markings: list[uuid.UUID]
    to_scopes: list[dict[str, Any]]
    to_markings: list[uuid.UUID]


@dataclass(frozen=True)
class MoveResult:
    moved: list[MovedItem]
    transitions: list[AccessTransition] = field(default_factory=list)

    @property
    def access_changed_count(self) -> int:
        return sum(item.count for item in self.transitions)


def _transitions(raw: list[dict[str, Any]]) -> list[AccessTransition]:
    return [
        AccessTransition(
            count=int(item["count"]),
            from_scopes=item["from_scopes"],
            from_markings=[uuid.UUID(value) for value in item["from_markings"]],
            to_scopes=item["to_scopes"],
            to_markings=[uuid.UUID(value) for value in item["to_markings"]],
        )
        for item in raw
    ]


def project_root(
    session: Session,
    project_id: uuid.UUID,
    *,
    actor: AuthUser | None = None,
) -> uuid.UUID:
    return _call(
        session, "SELECT lodge_library_root(:project)", {"project": project_id}, actor=actor
    )


def personal_folder(session: Session, project_id: uuid.UUID, *, actor: AuthUser) -> uuid.UUID:
    """The actor's My files folder in the project, created on first use."""
    return _call(
        session,
        "SELECT lodge_library_personal_folder(:project)",
        {"project": project_id},
        actor=actor,
    )


def create_folder(
    session: Session,
    project_id: uuid.UUID,
    parent_id: uuid.UUID | None,
    name: str,
    *,
    actor: AuthUser | None = None,
) -> uuid.UUID:
    return _call(
        session,
        "SELECT lodge_library_create_folder(:project, :parent, :name)",
        {"project": project_id, "parent": parent_id, "name": name},
        actor=actor,
    )


def rename_folder(
    session: Session,
    project_id: uuid.UUID,
    folder_id: uuid.UUID,
    name: str,
    *,
    actor: AuthUser | None = None,
) -> None:
    _call(
        session,
        "SELECT lodge_library_rename_folder(:project, :folder, :name) IS NULL",
        {"project": project_id, "folder": folder_id, "name": name},
        actor=actor,
    )


def ensure_paths(
    session: Session,
    project_id: uuid.UUID,
    parent_id: uuid.UUID | None,
    paths: Sequence[str],
    *,
    actor: AuthUser | None = None,
) -> dict[str, uuid.UUID]:
    raw = _call(
        session,
        "SELECT lodge_library_ensure_paths(:project, :parent, CAST(:paths AS text[]))",
        {"project": project_id, "parent": parent_id, "paths": list(paths)},
        actor=actor,
    )
    return {path: uuid.UUID(folder) for path, folder in raw.items()}


def move_items(
    session: Session,
    project_id: uuid.UUID,
    items: Sequence[ItemRef],
    destination_id: uuid.UUID,
    *,
    dry_run: bool = False,
    keep_sharing: bool = False,
    actor: AuthUser | None = None,
) -> MoveResult:
    """Move items; leaving My files opens them to the destination unless ``keep_sharing``."""
    if keep_sharing:
        session.execute(text("SELECT set_config('lodge.library_keep_sharing', 'on', true)"))
    raw = _call(
        session,
        "SELECT lodge_library_move(:project, CAST(:items AS jsonb), :destination, :dry)",
        {
            "project": project_id,
            "items": _items(items),
            "destination": destination_id,
            "dry": dry_run,
        },
        actor=actor,
    )
    # A refused move aborts the transaction, which discards the setting too.
    if keep_sharing:
        session.execute(text("SELECT set_config('lodge.library_keep_sharing', '', true)"))
    return MoveResult(
        moved=[
            MovedItem(item["type"], uuid.UUID(item["id"]), uuid.UUID(item["from_folder_id"]))
            for item in raw["moved"]
        ],
        transitions=_transitions(raw["transitions"]),
    )


def set_folder_access(
    session: Session,
    project_id: uuid.UUID,
    folder_id: uuid.UUID,
    *,
    scopes: list[dict[str, Any]],
    markings: Sequence[uuid.UUID],
    dry_run: bool = False,
    actor: AuthUser | None = None,
) -> list[AccessTransition]:
    raw = _call(
        session,
        "SELECT lodge_library_set_folder_access("
        ":project, :folder, CAST(:scopes AS jsonb), CAST(:markings AS uuid[]), :dry)",
        {
            "project": project_id,
            "folder": folder_id,
            "scopes": json.dumps(scopes),
            "markings": list(markings),
            "dry": dry_run,
        },
        actor=actor,
    )
    return _transitions(raw["transitions"])


@dataclass(frozen=True)
class TrashedItem:
    type: str
    id: uuid.UUID
    trash_id: uuid.UUID


def trash_items(
    session: Session,
    project_id: uuid.UUID,
    items: Sequence[ItemRef],
    *,
    actor: AuthUser | None = None,
    require_empty: bool = False,
) -> list[TrashedItem]:
    raw = _call(
        session,
        "SELECT lodge_library_trash(:project, CAST(:items AS jsonb), :require_empty)",
        {"project": project_id, "items": _items(items), "require_empty": require_empty},
        actor=actor,
    )
    return [
        TrashedItem(item["type"], uuid.UUID(item["id"]), uuid.UUID(item["trash_id"]))
        for item in raw["trashed"]
    ]


@dataclass(frozen=True)
class RestoreResult:
    restored: list[ItemRef]
    transitions: list[AccessTransition] = field(default_factory=list)


def restore_trash(
    session: Session,
    project_id: uuid.UUID,
    trash_ids: Sequence[uuid.UUID],
    *,
    actor: AuthUser | None = None,
) -> RestoreResult:
    raw = _call(
        session,
        "SELECT lodge_library_restore(:project, CAST(:trash AS uuid[]))",
        {"project": project_id, "trash": list(trash_ids)},
        actor=actor,
    )
    return RestoreResult(
        restored=[ItemRef(item["type"], uuid.UUID(item["id"])) for item in raw["restored"]],
        transitions=_transitions(raw["transitions"]),
    )


def unchangeable(
    session: Session,
    project_id: uuid.UUID,
    *,
    folders: Sequence[uuid.UUID] = (),
    trash_ids: Sequence[uuid.UUID] = (),
) -> set[uuid.UUID]:
    """The named folders (with everything below them) and trash batches that hold
    something the caller cannot read or change."""
    if not folders and not trash_ids:
        return set()
    rows = session.execute(
        text(
            "SELECT lodge_library_unchangeable("
            ":project, CAST(:folders AS uuid[]), CAST(:trash AS uuid[]))"
        ),
        {"project": project_id, "folders": list(folders), "trash": list(trash_ids)},
    )
    return {row[0] for row in rows}


def delete_forever(
    session: Session,
    project_id: uuid.UUID,
    trash_ids: Sequence[uuid.UUID],
    *,
    actor: AuthUser | None = None,
) -> int:
    return _call(
        session,
        "SELECT lodge_library_delete_forever(:project, CAST(:trash AS uuid[]))",
        {"project": project_id, "trash": list(trash_ids)},
        actor=actor,
    )


def purge_expired(session: Session, cutoff: datetime, limit: int = 200) -> int:
    return _call(
        session,
        "SELECT lodge_library_purge_expired(:cutoff, :limit)",
        {"cutoff": cutoff, "limit": limit},
    )


def create_shortcut(
    session: Session,
    project_id: uuid.UUID,
    folder_id: uuid.UUID,
    target_type: str,
    target_id: uuid.UUID,
    name: str | None = None,
    *,
    actor: AuthUser | None = None,
) -> uuid.UUID:
    return _call(
        session,
        "SELECT lodge_library_create_shortcut(:project, :folder, :kind, :target, :name)",
        {
            "project": project_id,
            "folder": folder_id,
            "kind": target_type,
            "target": target_id,
            "name": name,
        },
        actor=actor,
    )


def rename_shortcut(
    session: Session,
    project_id: uuid.UUID,
    shortcut_id: uuid.UUID,
    name: str | None,
    *,
    actor: AuthUser | None = None,
) -> None:
    _call(
        session,
        "SELECT lodge_library_rename_shortcut(:project, :shortcut, :name) IS NULL",
        {"project": project_id, "shortcut": shortcut_id, "name": name},
        actor=actor,
    )
