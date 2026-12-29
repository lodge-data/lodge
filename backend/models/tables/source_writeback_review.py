"""The write-back review: per original source, each field and whether its edits reach it.

Built by ``backend.modules.ontology.source_writeback.review``. A response
schema only; nothing here is stored.
"""

from __future__ import annotations

import uuid
from typing import Literal

from pydantic import BaseModel, Field

#: The action that fixes a problem: change the login, pick a column, or review settings.
WritebackFix = Literal["allow_edits", "reconnect", "pick_column", "review"]


class WritebackProblem(BaseModel):
    fix: WritebackFix
    reason: str
    #: The connection permission ``allow_edits`` requests.
    action: str | None = None
    #: The login to change for ``allow_edits`` and ``reconnect``.
    account_id: uuid.UUID | None = None


class WritebackTarget(BaseModel):
    datatable_id: uuid.UUID
    #: Where the column is, in the source's own words: a sheet tab or a table name.
    place: str
    column: str
    column_label: str


class WritebackField(BaseModel):
    key: str
    mapping_id: uuid.UUID
    property: str
    label: str
    entity_label: str
    #: ``writes``: edits reach the source. ``blocked``: they will once a setup step is
    #: done. ``read_only``: no source can take the edit (a computed value, a past
    #: event), so the field is never editable.
    status: Literal["writes", "blocked", "read_only"]
    #: Blocked only by a permission, a reconnect or a column to pick: edits are saved and
    #: queued until the step is done. Any other block refuses edits meanwhile.
    queued: bool = False
    problems: list[WritebackProblem]
    #: Why a read-only field is never written.
    note: str | None = None
    targets: list[WritebackTarget]


class WritebackSource(BaseModel):
    key: str
    kind: str
    name: str
    url: str | None = None
    connection_id: uuid.UUID | None = None
    fields: list[WritebackField]
    #: Edits saved in Lodge and queued until Lodge may edit this source.
    waiting_edits: int = 0


class WritebackSend(BaseModel):
    """An action the app runs that adds or changes something in another app.

    Not a field edit: a comment, a message, a new row. It has no column to trace."""

    operation: str
    label: str
    kind: str
    connection_name: str
    #: The connection permission it uses, such as ``asana.Story.create``.
    action: str
    #: Why it cannot be sent yet; ``None`` when nothing in Lodge stops it.
    problem: str | None = None


class WritebackReview(BaseModel):
    scope: Literal["app", "project", "restricted"]
    can_configure: bool = False
    sources: list[WritebackSource] = Field(default_factory=list)
    sends: list[WritebackSend] = Field(default_factory=list)

    def blocked(self) -> list[WritebackField]:
        return [f for s in self.sources for f in s.fields if f.status == "blocked"]


__all__ = [
    "WritebackField",
    "WritebackFix",
    "WritebackProblem",
    "WritebackReview",
    "WritebackSend",
    "WritebackSource",
    "WritebackTarget",
]
