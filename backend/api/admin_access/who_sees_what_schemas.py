"""Spot checks of a drafted change, and the live view, as the API publishes them."""

from __future__ import annotations

import uuid
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from backend.api.admin_access.change_set_schemas import AccessRecordGroup
from backend.api.response_models import SparseResponse

# A finished live view is stored on its job, so it may hold fields not named here.
_STORED = ConfigDict(extra="allow")

SpotCheckChange = Literal["gains", "loses"]


class AccessCheckedRecord(BaseModel):
    id: str
    name: str
    group: str


class SpotCheckPerson(BaseModel):
    ref: str
    name: str
    email: str | None
    role: str | None
    administrator: bool


class SpotCheckRecordLine(AccessCheckedRecord):
    """Whether the person opens this record after the change, and why."""

    can_open: bool
    change: SpotCheckChange | None
    reason: str


class PersonSpotCheck(BaseModel):
    """The records one person sees after a drafted change, changes first."""

    person: SpotCheckPerson
    total: int
    records: list[SpotCheckRecordLine]


class SpotCheckPersonLine(BaseModel):
    """Whether this person opens the record after the change, and why."""

    ref: str
    name: str
    role: str | None
    can_open: bool
    change: SpotCheckChange | None
    reason: str


class RecordSpotCheck(BaseModel):
    """Who sees one record after a drafted change."""

    record: AccessCheckedRecord
    people: list[SpotCheckPersonLine]


class WhoSeesWhatStarted(BaseModel):
    job_id: uuid.UUID


class LiveAccessCounts(SparseResponse):
    """How many records of one kind a person can open now."""

    model_config = _STORED

    total: int
    count: int
    matches_preview: bool | None = Field(
        default=None, description="Present when compared with an approved change."
    )
    preview_count: int | None = Field(
        default=None, description="What the approved change's preview expected."
    )


class LiveAccessPerson(SparseResponse):
    """One person: their counts in the summary, or whether they open the record."""

    model_config = _STORED

    ref: str
    name: str
    role: str | None
    kind: str | None = None
    principal_id: str | None = None
    email: str | None = None
    administrator: bool | None = None
    groups: dict[str, LiveAccessCounts] | None = Field(
        default=None, description="Summary view: counts keyed by record group."
    )
    can_open: bool | None = Field(default=None, description="Record view.")
    reason: str | None = Field(default=None, description="Record view: why, in one line.")


class LiveAccessWarning(BaseModel):
    """A data-driven grant that gives nobody a key right now, with why."""

    model_config = _STORED

    code: str
    rule: str
    name: str
    input_state: str
    reason: str
    message: str


class LiveAccessComparison(BaseModel):
    model_config = _STORED

    change_set_id: str
    mismatches: int


class LiveAccessSubject(BaseModel):
    model_config = _STORED

    name: str
    role: str | None


class LiveAccessRecordLine(AccessCheckedRecord):
    model_config = _STORED

    can_open: bool
    reason: str


class LiveAccessRecord(SparseResponse):
    model_config = _STORED

    id: str
    name: str | None = None
    group: str | None = None


class LiveAccessResult(SparseResponse):
    """What people can open now, as the database enforces it.

    ``view`` says which fields are present: ``people`` and ``warnings`` in the
    summary, ``person`` and ``records`` in the person view, ``record`` and
    ``people`` in the record view. A cancelled read has only ``cancelled``.
    """

    model_config = _STORED

    kind: str | None = None
    view: str | None = Field(default=None, description="summary, person or record.")
    groups: list[AccessRecordGroup] | None = None
    rules_applying: int | None = Field(
        default=None, description="Saved rules that have not reached every record and person yet."
    )
    records_on_hold: int | None = Field(
        default=None, description="Records nobody opens until their access is worked out."
    )
    people: list[LiveAccessPerson] | None = None
    preview_comparison: LiveAccessComparison | None = Field(
        default=None, description="Present when compared with an approved change."
    )
    warnings: list[LiveAccessWarning] | None = None
    person: LiveAccessSubject | None = None
    records: list[LiveAccessRecordLine] | None = None
    record: LiveAccessRecord | None = None
    cancelled: bool | None = None


class WhoSeesWhatJob(BaseModel):
    """The live view's progress, and its result once it finished."""

    job_id: uuid.UUID
    status: str
    error: str | None
    result: LiveAccessResult | None
