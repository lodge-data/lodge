"""Lightweight committed-resource views for branch merge execution."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Protocol


class BranchCommitEntryView(Protocol):
    """The immutable commit fields merge promotion actually reads."""

    @property
    def id(self) -> uuid.UUID: ...

    @property
    def resource_kind(self) -> str: ...

    @property
    def resource_id(self) -> uuid.UUID: ...

    @property
    def logical_resource_id(self) -> uuid.UUID: ...

    @property
    def display_name(self) -> str: ...

    @property
    def change_type(self) -> str: ...

    @property
    def fingerprint(self) -> str: ...


@dataclass(frozen=True, slots=True)
class MergeCommitEntry:
    """A compact value object that does not enter SQLAlchemy's identity map."""

    id: uuid.UUID
    resource_kind: str
    resource_id: uuid.UUID
    logical_resource_id: uuid.UUID
    display_name: str
    change_type: str
    fingerprint: str


#: The merge run's report key that records that the requester acknowledged the
#: other projects using an entity type the merge deprecates or deletes.
ACKNOWLEDGE_TYPE_DEPENDENTS = "acknowledge_type_dependents"
#: The merge run's report key that records that the requester acknowledged
#: overlapping relationship or operation types already present in Main.
ACKNOWLEDGE_OVERLAPS = "acknowledge_overlaps"


__all__ = [
    "ACKNOWLEDGE_OVERLAPS",
    "ACKNOWLEDGE_TYPE_DEPENDENTS",
    "BranchCommitEntryView",
    "MergeCommitEntry",
]
