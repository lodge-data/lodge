"""Where a request or job asks new assets to be created in the Library.

A client browsing a folder names it in ``X-Lodge-Library-Folder`` on the requests
that create assets. The id is only a request: the database places a new asset in
that folder when the caller can see it. An unusable destination refuses creation
so a failed placement cannot publish a private upload in the project root.
Without a folder, a person's own work lands in their My files.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Literal

LIBRARY_FOLDER_HEADER = "x-lodge-library-folder"

_current_library_folder: ContextVar[uuid.UUID | None] = ContextVar(
    "lodge_library_folder", default=None
)


def get_library_folder() -> uuid.UUID | None:
    return _current_library_folder.get()


def parse_library_folder(value: str | None) -> uuid.UUID | None:
    if not value:
        return None
    try:
        return uuid.UUID(value.strip())
    except ValueError as exc:
        raise ValueError("Invalid Library folder") from exc


@contextmanager
def library_folder_scope(folder_id: uuid.UUID | None) -> Iterator[None]:
    token = _current_library_folder.set(folder_id)
    try:
        yield
    finally:
        _current_library_folder.reset(token)


# Where a new asset goes when no folder is named. "personal" sends it to the
# acting person's My files: interactive requests and agents working for a
# person. "shared" marks automation (pipelines, connectors, schedules), which
# never creates private items even inside a person's request or agent turn.
# Unset means the project root.
LibraryDestination = Literal["personal", "shared"]

_current_destination: ContextVar[LibraryDestination | None] = ContextVar(
    "lodge_library_destination", default=None
)
# The person whose My files a system worker places a new asset in, captured
# from the request that queued the work.
_current_owner: ContextVar[uuid.UUID | None] = ContextVar("lodge_library_owner", default=None)


def get_library_destination() -> LibraryDestination | None:
    return _current_destination.get()


def get_library_owner() -> uuid.UUID | None:
    return _current_owner.get()


@contextmanager
def library_owner_scope(owner: uuid.UUID | None) -> Iterator[None]:
    """Restore a captured library owner for a local unit of work."""
    token = _current_owner.set(owner)
    try:
        yield
    finally:
        _current_owner.reset(token)


def set_request_personal_default() -> None:
    """A person's request defaults new assets to their My files; the first stamp wins."""
    if _current_destination.get() is None:
        _current_destination.set("personal")


@contextmanager
def library_destination_scope(destination: LibraryDestination | None) -> Iterator[None]:
    token = _current_destination.set(destination)
    try:
        yield
    finally:
        _current_destination.reset(token)


@contextmanager
def personal_default_scope() -> Iterator[None]:
    """Agent work for a person; automation that already chose "shared" keeps it."""
    if _current_destination.get() is not None:
        yield
        return
    with library_destination_scope("personal"):
        yield


@dataclass(frozen=True)
class DeferredDestination:
    """A request's placement choice, carried to the worker that creates the asset."""

    folder_id: uuid.UUID | None
    owner_id: uuid.UUID | None

    def as_payload(self) -> dict[str, str | None]:
        return {
            "folder_id": str(self.folder_id) if self.folder_id else None,
            "owner_id": str(self.owner_id) if self.owner_id else None,
        }

    @classmethod
    def from_payload(cls, payload: dict[str, str | None] | None) -> DeferredDestination:
        payload = payload or {}
        folder, owner = payload.get("folder_id"), payload.get("owner_id")
        return cls(uuid.UUID(folder) if folder else None, uuid.UUID(owner) if owner else None)


def capture_destination(person_id: uuid.UUID | None) -> DeferredDestination:
    """The current request's destination: its named folder, else ``person_id``'s My files."""
    folder = get_library_folder()
    if folder is not None:
        return DeferredDestination(folder, None)
    if get_library_destination() == "personal" and person_id is not None:
        return DeferredDestination(None, person_id)
    return DeferredDestination(None, None)


@contextmanager
def deferred_destination_scope(destination: DeferredDestination) -> Iterator[None]:
    """Apply a captured destination inside system work."""
    owner_token = _current_owner.set(destination.owner_id)
    try:
        with (
            library_folder_scope(destination.folder_id),
            library_destination_scope("personal" if destination.owner_id else "shared"),
        ):
            yield
    finally:
        _current_owner.reset(owner_token)


def clear_library_destination() -> None:
    """Reset to no destination; used between worker messages."""
    _current_library_folder.set(None)
    _current_destination.set(None)
    _current_owner.set(None)
