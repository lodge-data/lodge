"""Where one value of a published app came from, as its viewer may see it.

A published app tags the values it shows with the record (and property) they
were read from. Clicking one asks this module for the value's sources and the
chain upstream of it. Each piece goes through the checks the app's own reads
go through, as the viewer: the record and the property (row-level security,
property rules and the ``embed`` requirement of public disclosure), each
source table, document, record or connector (``hidden_ids``: row-level
security plus ``embed``), the source row's cells (the governed table reader
plus column ``embed`` rules), each lineage step, and the publication's source
approvals (only its own project and the source projects its owners approved).
Documents also need the app to release them as evidence.

Anything the viewer may not see is left out whole, with no name, id or
locator; ``withheld`` says that something was.
"""

from __future__ import annotations

import json
import uuid
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind, model_for
from backend.modules.lineage.access import load_project_ids
from backend.modules.permissions.data_access.record_admission import hidden_ids

#: Sources read per request; ``next_cursor`` continues an entity's list.
SOURCE_PAGE = 50
#: Inputs of a derived value answered per request: one "Show more" step.
INPUT_PAGE = 25
#: Provenance records read per input to name its sources; more are one click away.
INPUT_SOURCE_RECORDS = 20

Ref = tuple[AssetKind, uuid.UUID]
#: An upstream -> downstream lineage edge.
Edge = tuple[Ref, Ref]


@dataclass(frozen=True)
class ValueTarget:
    """The tagged value: an entity or relationship, and optionally its property."""

    kind: AssetKind
    id: uuid.UUID
    property_name: str | None

    @property
    def traced_property(self) -> str | None:
        """The stored value whose sources are read: the property, or a record's name."""
        if self.property_name is not None:
            return self.property_name
        return "canonical_name" if self.kind is AssetKind.ENTITY else None


class SourceRow(BaseModel):
    """The source row a value was read from, with the cells the viewer may read."""

    number: int | None = None
    cells: dict[str, Any] = Field(default_factory=dict)
    #: The columns the value was read from, among ``cells``.
    columns: list[str] = Field(default_factory=list)


class ValueSourceItem(BaseModel):
    """One source of the value: a table row, a document passage or a record."""

    kind: str
    id: uuid.UUID | None = None
    name: str | None = None
    row: SourceRow | None = None
    #: The connection the table is synced from, when the viewer may see it.
    connector: str | None = None
    #: The file the table was read from, when the viewer may see its connection.
    file: str | None = None
    page: int | None = None
    quote: str | None = None


class LineageStep(BaseModel):
    kind: AssetKind
    id: uuid.UUID
    name: str | None = None
    #: Steps from the value's record; 1 is a direct input.
    depth: int


class PublicValueSource(BaseModel):
    """A value's sources and upstream chain, filtered for the viewer."""

    #: The record's name, when the viewer may read it.
    name: str | None = None
    sources: list[ValueSourceItem] = Field(default_factory=list)
    next_cursor: str | None = None
    #: The upstream steps, on the first page only (a cursor page repeats none).
    lineage: list[LineageStep] = Field(default_factory=list)
    #: Some source, row, cell or step exists that the viewer may not see.
    withheld: bool = False


class ValueInputRef(BaseModel):
    """One input of a derived value: an entity or relationship, and optionally its property."""

    entity_id: uuid.UUID | None = None
    relationship_id: uuid.UUID | None = None
    property_name: str | None = Field(default=None, min_length=1, max_length=128)

    @model_validator(mode="after")
    def _names_one_record(self) -> ValueInputRef:
        if (self.entity_id is None) == (self.relationship_id is None):
            raise ValueError("Name exactly one of entity_id and relationship_id.")
        return self


class ValueInputsRequest(BaseModel):
    refs: list[ValueInputRef] = Field(min_length=1, max_length=INPUT_PAGE)


class ValueInput(BaseModel):
    """What one input is, as the viewer may see it.

    ``withheld``: the viewer may not read the record or the property, and
    nothing else about it is said. ``deleted``: the record no longer exists.
    """

    status: Literal["shown", "deleted", "withheld"]
    #: The record's name, or a relationship's type, when the viewer may read it.
    name: str | None = None
    #: The record's type (an entity type or a relationship type).
    type: str | None = None
    #: The property's value in force; ``None`` when the property is empty.
    value: Any = None
    #: The tables, documents and records the value was read from, each once.
    sources: list[ValueSourceItem] = Field(default_factory=list)
    #: More provenance exists than the summary read; the input's detail lists it.
    more_sources: bool = False
    #: Some source of this input exists that the viewer may not see.
    withheld_sources: bool = False


class ValueInputs(BaseModel):
    """One page of a derived value's inputs, in request order."""

    inputs: list[ValueInput]
    #: Some input, or some source of one, exists that the viewer may not see.
    withheld: bool = False


def _project_scoped(kind: AssetKind) -> bool:
    """Whether a ``kind`` row names its project, so admission can be scoped to it."""
    model = model_for(kind)
    return model is not Project and "project_id" in model.__table__.c  # type: ignore[attr-defined]


def admitted_refs(
    session: Session, projects: frozenset[uuid.UUID], refs: Iterable[Ref]
) -> set[Ref]:
    """The refs the viewer may be shown: in a project the app reads, and not hidden.

    ``session`` is the viewer's governed connection, so row-level security
    hides a row outright; ``hidden_ids`` adds the ``embed`` requirement of
    public disclosure. A kind with no project scope is never admitted.
    """

    scoped = [ref for ref in dict.fromkeys(refs) if _project_scoped(ref[0])]
    grouped: dict[tuple[AssetKind, uuid.UUID], list[uuid.UUID]] = defaultdict(list)
    for (kind, asset_id), project in load_project_ids(session, scoped).items():
        if project is not None and project in projects:
            grouped[(kind, project)].append(asset_id)
    admitted: set[Ref] = set()
    for (kind, project), ids in grouped.items():
        hidden = hidden_ids(session, project, kind, ids)
        admitted.update((kind, asset_id) for asset_id in ids if asset_id not in hidden)
    return admitted


def reachable_lineage(
    origin: Ref, steps: Mapping[Ref, LineageStep], edges: Iterable[Edge]
) -> list[LineageStep]:
    """The admitted steps reachable upstream from ``origin`` through admitted steps only.

    A step reached only through a withheld one is left out too: showing it
    would place a hidden step between the value and that source.
    """

    parents: dict[Ref, list[Ref]] = defaultdict(list)
    for upstream, downstream in edges:
        parents[downstream].append(upstream)
    seen: set[Ref] = {origin}
    frontier = [origin]
    while frontier:
        for parent in parents.get(frontier.pop(), []):
            if parent in steps and parent not in seen:
                seen.add(parent)
                frontier.append(parent)
    return sorted(
        (steps[ref] for ref in seen if ref != origin),
        key=lambda step: (step.depth, step.kind.value, step.name or ""),
    )


def _locator(record: Mapping[str, Any]) -> Mapping[str, Any]:
    source = record.get("source") or {}
    locator = source.get("locator")
    return locator if isinstance(locator, Mapping) else {}


def source_ref(record: Mapping[str, Any]) -> Ref | None:
    """The asset a provenance record names as its source, if it names one."""

    source = record.get("source") or {}
    raw_kind, raw_id = source.get("kind"), source.get("id")
    if record.get("document_id"):
        raw_kind, raw_id = AssetKind.DOCUMENT.value, record["document_id"]
    try:
        return AssetKind(str(raw_kind)), uuid.UUID(str(raw_id))
    except ValueError:
        return None


def row_key(record: Mapping[str, Any]) -> str | None:
    key = _locator(record).get("row_key")
    return key if isinstance(key, str) and key else None


def read_columns(record: Mapping[str, Any]) -> list[str]:
    columns = _locator(record).get("columns") or record.get("source_columns") or []
    if isinstance(columns, Mapping):
        columns = list(columns)
    return [str(column) for column in columns if isinstance(column, str)]


def page_number(record: Mapping[str, Any]) -> int | None:
    page = _locator(record).get("page_number")
    return page if isinstance(page, int) else None


def row_locator(key: str) -> str:
    return json.dumps({"row_key": key})


__all__ = [
    "INPUT_PAGE",
    "INPUT_SOURCE_RECORDS",
    "SOURCE_PAGE",
    "Edge",
    "LineageStep",
    "PublicValueSource",
    "Ref",
    "SourceRow",
    "ValueInput",
    "ValueInputRef",
    "ValueInputs",
    "ValueInputsRequest",
    "ValueSourceItem",
    "ValueTarget",
    "admitted_refs",
    "page_number",
    "reachable_lineage",
    "read_columns",
    "row_key",
    "row_locator",
    "source_ref",
]
