"""Which fields an app edits, where each one's original source is, and whether edits reach it.

The review groups fields by original source (one Google Sheets file, one
HubSpot connection), never by mapping, because that is where a builder looks
to see what will fall out of sync. Each field's verdict (``verdict.py``) is
"writes", "blocked" (writes once a setup step is done) or "read-only" (no
source can take the edit). Targets come from lineage (``targets.py``), so a
field needs no setup to write back. A field Lodge computes, or that has no
target, sits under the source its table is derived from.

It reads configuration and lineage only: no rows, credentials or providers.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Any, Literal

from sqlmodel import Session, col, select

from backend.core.connectors.providers.google_drive.sheets_cells import column_letters
from backend.core.ontology.branch_scope import branch_scope_clause
from backend.core.tables.ingestion.column_schema import is_internal_column
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.ontology_property_definitions import OntologyPropertyDefinition
from backend.models.tables.source_writeback_review import (
    WritebackField,
    WritebackProblem,
    WritebackReview,
    WritebackSource,
    WritebackTarget,
)
from backend.models.tables.source_writebacks import SourceWriteback
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.source_writeback.configure import mapped_properties
from backend.modules.ontology.source_writeback.ledger import queued_clause
from backend.modules.ontology.source_writeback.readiness import Problem, all_queue
from backend.modules.ontology.source_writeback.verdict import (
    INVALID_SETTINGS,
    SourceTables,
    TargetCheck,
    Verdict,
    mapped_verdicts,
)

UNAVAILABLE_SOURCE = "unavailable"


def _humanize(name: str) -> str:
    words = name.replace("_", " ").strip()
    return words[:1].upper() + words[1:] if words else name


def _labels(
    session: Session, project_id: uuid.UUID, types: set[str], names: set[str]
) -> tuple[dict[str, str], dict[tuple[str, str], str]]:
    """Entity type labels, and (type, property) labels where the project names one."""
    entity_labels: dict[str, str] = {}
    property_labels: dict[tuple[str, str], str] = {}
    definitions = session.exec(
        select(EntityTypeDefinition).where(
            EntityTypeDefinition.project_id == project_id,
            col(EntityTypeDefinition.name).in_(types),
            branch_scope_clause(EntityTypeDefinition),
        )
    ).all()
    for definition in definitions:
        entity_labels[definition.name] = definition.display_name
        for item in definition.properties or []:
            label = isinstance(item, dict) and (item.get("display_name") or item.get("label"))
            if label and item.get("name") in names:
                property_labels[(definition.name, str(item["name"]))] = str(label)
    shared = session.exec(
        select(OntologyPropertyDefinition.name, OntologyPropertyDefinition.display_name).where(
            OntologyPropertyDefinition.project_id == project_id,
            col(OntologyPropertyDefinition.name).in_(names),
            branch_scope_clause(OntologyPropertyDefinition),
        )
    ).all()
    for name, label in shared:
        for entity in types:
            if label:
                property_labels.setdefault((entity, name), label)
    return entity_labels, property_labels


def _sheet(table: Any) -> tuple[str, str] | None:
    path = str(table.source_path or "")
    file_id, _, tab = path.partition("#sheet=")
    return (file_id, tab) if table.connector_type == "google_drive" and tab and file_id else None


def _source_of(table: Any) -> WritebackSource:
    sheet = _sheet(table)
    if sheet is not None:
        file_id, tab = sheet
        suffix = f" - {tab}"
        name = str(table.display_name)
        name = name[: -len(suffix)] if name.endswith(suffix) else str(table.connection_name or name)
        return WritebackSource(
            key=f"google_sheet:{file_id}",
            kind="google_drive",
            name=name,
            url=f"https://docs.google.com/spreadsheets/d/{file_id}/edit",
            connection_id=table.connector_config_id,
            fields=[],
        )
    return WritebackSource(
        key=f"connection:{table.connector_config_id}",
        kind=str(table.connector_type),
        name=str(table.connection_name or table.display_name),
        connection_id=table.connector_config_id,
        fields=[],
    )


def _target(table: Any, column: str) -> WritebackTarget:
    sheet = _sheet(table)
    label = _humanize(column)
    if sheet is not None and column.startswith("unnamed_"):
        names = [
            c.get("name") for c in table.columns or [] if not is_internal_column(c.get("name"))
        ]
        if column in names:
            label = f"Column {column_letters(names.index(column))}"
    return WritebackTarget(
        datatable_id=table.id,
        place=sheet[1] if sheet else str(table.display_name),
        column=column,
        column_label=label,
    )


def _problem(found: Problem, table: Any) -> WritebackProblem:
    return WritebackProblem(
        fix=found.fix,
        reason=found.reason,
        action=found.action,
        account_id=table.account_id if table is not None else None,
    )


def _status(checks: list[TargetCheck]) -> Literal["writes", "blocked", "read_only"]:
    if any(check.found is not None and not isinstance(check.found, Problem) for check in checks):
        return "read_only"
    return "blocked" if any(isinstance(check.found, Problem) for check in checks) else "writes"


class _Builder:
    def __init__(self, tables: SourceTables) -> None:
        self.tables = tables
        self.sources: dict[str, WritebackSource] = {}
        self._source_of: dict[uuid.UUID, WritebackSource] = {}
        self._targets: dict[tuple[uuid.UUID, str], WritebackTarget] = {}

    def add(self, source: WritebackSource, field: WritebackField) -> None:
        self.sources.setdefault(source.key, source).fields.append(field)

    def source_of(self, table_id: uuid.UUID) -> WritebackSource:
        if table_id not in self._source_of:
            table = self.tables.get(table_id)
            self._source_of[table_id] = (
                WritebackSource(
                    key=UNAVAILABLE_SOURCE, kind="", name="Unavailable source", fields=[]
                )
                if table is None or not table.connector_type
                else _source_of(table)
            )
        return self._source_of[table_id]

    def target(self, table_id: uuid.UUID, column: str) -> WritebackTarget:
        key = (table_id, column)
        if key not in self._targets:
            self._targets[key] = _target(self.tables.get(table_id), column)
        return self._targets[key]

    def field(self, base: dict[str, Any], found: Verdict) -> None:
        """One row per source the field writes to; a target-less field joins its upstream."""
        if not found.checks:
            home = sorted(
                (self.source_of(table_id) for table_id in found.upstream), key=lambda s: s.key
            )
            problems = (
                [WritebackProblem(fix="pick_column", reason=found.reason or "")]
                if found.untraced
                else []
            )
            self.add(
                home[0] if home else self.source_of(uuid.UUID(int=0)),
                WritebackField(
                    **base,
                    status="blocked" if found.untraced else "read_only",
                    queued=found.queued,
                    note=None if found.untraced else found.reason,
                    problems=problems,
                    targets=[],
                ),
            )
            return
        by_source: dict[str, list[TargetCheck]] = {}
        for check in found.checks:
            by_source.setdefault(self.source_of(check.table_id).key, []).append(check)
        for checks in by_source.values():
            status = _status(checks)
            problems = list(
                {
                    (p.fix, p.reason, p.account_id): p
                    for p in (
                        _problem(check.found, self.tables.get(check.table_id))
                        for check in checks
                        if isinstance(check.found, Problem)
                    )
                }.values()
            )
            note = next(
                (
                    check.found.reason
                    for check in checks
                    if check.found is not None and not isinstance(check.found, Problem)
                ),
                None,
            )
            queued = status == "blocked" and all_queue(check.found for check in checks)
            self.add(
                self.source_of(checks[0].table_id),
                WritebackField(
                    **base,
                    status=status,
                    queued=queued,
                    problems=[] if status == "read_only" else problems,
                    note=note if status == "read_only" else None,
                    targets=[
                        self.target(check.table_id, check.column)
                        for check in checks
                        if self.tables.get(check.table_id) is not None
                    ],
                ),
            )


def build_review(
    session: Session,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    fields: Mapping[str, set[str]] | None,
    *,
    scope: Literal["app", "project"],
    can_configure: bool,
) -> WritebackReview:
    """``fields`` None reviews every mapped property; type "" is a target of unknown type."""
    m = TabularOntologyMapping
    mappings = session.exec(
        select(m).where(m.project_id == project_id, m.status == "active", branch_scope_clause(m))
    ).all()
    chosen: list[tuple[TabularOntologyMapping, dict[str, str]]] = []
    for mapping in [] if fields == {} else mappings:
        entity = (mapping.mapping_config or {}).get("entity_type") or ""
        mapped = mapped_properties(mapping)
        if fields is not None:
            wanted = fields.get(entity, set()) | fields.get("", set())
            mapped = {name: column for name, column in mapped.items() if name in wanted}
        if mapped:
            chosen.append((mapping, mapped))
    review = WritebackReview(scope=scope, can_configure=can_configure)
    if not chosen:
        return review
    tables, found = mapped_verdicts(session, project_id, tenant_id, chosen)
    entity_labels, property_labels = _labels(
        session,
        project_id,
        {item.entity_type for item in found},
        {item.property_name for item in found},
    )
    builder = _Builder(tables)
    for item in found:
        if item.found is None:
            # Lodge's own property: no source to reach.
            continue
        base: dict[str, Any] = {
            "key": f"{item.mapping.id}:{item.property_name}",
            "mapping_id": item.mapping.id,
            "property": item.property_name,
            "label": property_labels.get((item.entity_type, item.property_name))
            or _humanize(item.property_name),
            "entity_label": entity_labels.get(item.entity_type) or _humanize(item.entity_type),
        }
        if item.invalid:
            builder.add(
                builder.source_of(item.mapping.datatable_id),
                WritebackField(
                    **base,
                    status="blocked",
                    problems=[WritebackProblem(fix="review", reason=INVALID_SETTINGS)],
                    targets=[],
                ),
            )
            continue
        builder.field(base, item.found)
    _count_waiting(session, project_id, builder)
    review.sources = sorted(builder.sources.values(), key=lambda s: s.name.casefold())
    return review


def _count_waiting(session: Session, project_id: uuid.UUID, builder: _Builder) -> None:
    """Each source's queued edits: distinct (record, property) kept in Lodge, not yet written.

    An edit with no cell yet (its column is still to be named) counts under the
    source its field is listed under.
    """
    rows = session.exec(
        select(
            SourceWriteback.source_datatable_id,
            SourceWriteback.mapping_id,
            SourceWriteback.entity_id,
            SourceWriteback.property_name,
        )
        .where(SourceWriteback.project_id == project_id, queued_clause())
        .distinct()
    ).all()
    if not rows:
        return
    listed: dict[str, set[str]] = {}
    for source in builder.sources.values():
        for item in source.fields:
            listed.setdefault(item.key, set()).add(source.key)
    builder.tables.load({table_id for table_id, _, _, _ in rows if table_id is not None})
    edits: dict[str, set[tuple[Any, str]]] = {}
    for table_id, mapping_id, entity_id, name in rows:
        keys = (
            {builder.source_of(table_id).key}
            if table_id is not None
            else listed.get(f"{mapping_id}:{name}", set())
        )
        for key in keys & builder.sources.keys():
            edits.setdefault(key, set()).add((entity_id, name))
    for key, found in edits.items():
        builder.sources[key].waiting_edits = len(found)


def review_lines(review: WritebackReview) -> list[str]:
    """The review as plain lines, for the CLI and build warnings: one per blocked source."""
    if review.scope == "restricted":
        return [
            "Ask a project administrator to verify source write-back before publishing. "
            "Your access does not allow this check."
        ]
    lines: list[str] = []
    for source in review.sources:
        for queued in (False, True):
            blocked = [f for f in source.fields if f.status == "blocked" and f.queued == queued]
            if not blocked:
                continue
            names = ", ".join(sorted({f.label for f in blocked}))
            reasons = "; ".join(sorted({p.reason for f in blocked for p in f.problems}))
            count = len({f.key for f in blocked})
            noun = "field" if count == 1 else "fields"
            fate = "are saved in Lodge and wait for it" if queued else "won't reach it"
            lines.append(f"{source.name}: edits to {count} {noun} {fate} ({names}). {reasons}")
    if lines and review.scope == "project":
        lines.insert(0, "Project-wide check: Lodge could not tell which fields this app edits.")
    return lines


__all__ = [
    "WritebackField",
    "WritebackProblem",
    "WritebackReview",
    "WritebackSource",
    "WritebackTarget",
    "build_review",
    "review_lines",
]
