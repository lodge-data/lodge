"""Wire models of a derived value's breakdown.

A value an app computed from many stored values (``derivedSum``,
``derivedCount`` and friends in ``@lodge/sdk``) names every value it read. The
breakdown answers, for the person viewing it, how those values group: by record
type, status, the record each one belongs to, a category or a month, each
group's count and share of the measure, and one page of the records in the
current group. Only what the viewer may read is counted; the rest is a count of
hidden contributors and nothing else.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, model_validator

#: The most references one derived value may list (the value menu's own bound).
MAX_BREAKDOWN_REFS = 100_000
#: The deepest drill path: type, then status, then owner, then month.
MAX_PATH = 4
MAX_PROPERTY = 128
#: Properties one record may be read for.
MAX_REF_PROPERTIES = 64
MAX_WHERE = 200
MAX_SEARCH = 200
MAX_KEY = 600
MAX_PAGE = 200

AggregateOp = Literal["count", "sum", "average", "min", "max", "completeness", "other"]
SortOrder = Literal["asc", "desc"]


class BreakdownRef(BaseModel):
    """One record the derived value read, and which of its properties it read.

    The menu sends each record once with every property the app read from it,
    so a value that read three properties of a thousand records sends a
    thousand entries.
    """

    entity_id: uuid.UUID | None = None
    relationship_id: uuid.UUID | None = None
    property_names: list[Annotated[str, Field(min_length=1, max_length=MAX_PROPERTY)]] = Field(
        default_factory=list, max_length=MAX_REF_PROPERTIES
    )

    @model_validator(mode="after")
    def _one_target(self) -> "BreakdownRef":
        if (self.entity_id is None) == (self.relationship_id is None):
            raise ValueError("A reference names exactly one entity or relationship")
        return self


class BreakdownHow(BaseModel):
    """How the app says it computed the value, when it says so."""

    op: AggregateOp
    measure: str | None = Field(default=None, min_length=1, max_length=MAX_PROPERTY)
    where: str | None = Field(default=None, min_length=1, max_length=MAX_WHERE)


class BreakdownFilter(BaseModel):
    """One step of the drill path: a dimension and the group chosen in it."""

    dimension: str = Field(min_length=1, max_length=MAX_PROPERTY + 16)
    key: str = Field(max_length=MAX_KEY)


class BreakdownRequest(BaseModel):
    refs: list[BreakdownRef] = Field(min_length=1, max_length=MAX_BREAKDOWN_REFS)
    how: BreakdownHow | None = None
    path: list[BreakdownFilter] = Field(default_factory=list, max_length=MAX_PATH)
    search: str | None = Field(default=None, max_length=MAX_SEARCH)
    #: ``impact`` orders records by their measure, largest first; ``name`` and
    #: ``field:<name>`` order by that column.
    sort: str = Field(default="impact", max_length=MAX_PROPERTY + 8)
    order: SortOrder = "desc"
    offset: int = Field(default=0, ge=0, le=MAX_BREAKDOWN_REFS)
    limit: int = Field(default=50, ge=1, le=MAX_PAGE)


class BreakdownField(BaseModel):
    """A column a record shows: a property, the record's status or a linked record."""

    name: str
    label: str
    value_type: Literal["number", "date", "boolean", "text"]


class BreakdownGroup(BaseModel):
    #: The empty key is the group of records with no value in the dimension.
    key: str
    #: The group's name as stored (a status, a linked record, a category);
    #: ``None`` when the client names it (months, years, yes/no, not set).
    label: str | None
    count: int
    #: Sum of the measure over the group's records that have one.
    total: float | None
    #: The linked record a ``related`` group stands for.
    entity_id: uuid.UUID | None = None


DimensionKind = Literal["type", "state", "related", "category", "boolean", "month", "year"]


class BreakdownDimension(BaseModel):
    id: str
    label: str
    kind: DimensionKind
    groups: list[BreakdownGroup]


class BreakdownMeasure(BaseModel):
    name: str
    #: The record-table column (``BreakdownField.name``) that holds it.
    field: str
    label: str
    #: Sum over every readable contributor in the current group with a number.
    total: float
    counted: int
    #: Readable contributors whose measure this viewer may not see.
    withheld: int


class BreakdownRecord(BaseModel):
    id: uuid.UUID
    kind: Literal["entity", "relationship"]
    name: str | None
    type_label: str
    measure: float | None
    #: The property the value read from this record that its own menu opens
    #: on: the measure when it was read, else the first one read.
    property: str | None
    values: dict[str, Any]


class BreakdownContributors(BaseModel):
    #: Distinct records the references name.
    total: int
    #: Records this viewer may read.
    shown: int
    #: Records this viewer may not read. Never broken down further.
    hidden: int
    #: Records that no longer exist.
    deleted: int


class BreakdownRecords(BaseModel):
    items: list[BreakdownRecord]
    total: int
    offset: int
    has_more: bool


class BreakdownResponse(BaseModel):
    contributors: BreakdownContributors
    #: Record types among the readable contributors, most first.
    types: list[BreakdownGroup]
    #: The properties the references read, in the order the app read them.
    reads: list[BreakdownField]
    measure: BreakdownMeasure | None
    #: How many readable contributors are in the current drill path.
    filtered: int
    filtered_total: float | None
    dimensions: list[BreakdownDimension]
    fields: list[BreakdownField]
    records: BreakdownRecords
