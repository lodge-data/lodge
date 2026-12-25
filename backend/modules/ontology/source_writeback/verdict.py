"""Whether an edit of one mapped property reaches its source: writes, blocked, or read-only.

A property either writes back, is blocked by a setup step someone can take
(allow edits, reconnect, pick a column), or is read-only because no source
can take it (a computed value, a record of a past event, a field the
provider never lets anyone change). An edit blocked only by a permission or a
reconnect is kept in Lodge and queued until the step is done (``queued``);
any other block refuses the edit, so nothing drifts from its source.

The verdict reads configuration and lineage only, so the review, the record
editor and apps can all show it before anyone types. Writing re-checks
everything against the record's rows (``plan.py``).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any, Literal

from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import branch_scope_clause
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMapping,
)
from backend.modules.ontology.source_writeback.configure import mapped_properties
from backend.modules.ontology.source_writeback.readiness import (
    EVENT_REASON,
    Problem,
    ReadOnly,
    all_queue,
    check_target,
    source_tables,
)
from backend.modules.ontology.source_writeback.settings import (
    SourceWritebackSettingsError,
    WritebackSettings,
    parse_settings,
)
from backend.modules.ontology.source_writeback.targets import (
    Lineage,
    property_targets,
)

Status = Literal["writes", "blocked", "read_only"]


@dataclass(frozen=True)
class TargetCheck:
    """One synced column an edit is written to, and what stops it, if anything."""

    table_id: uuid.UUID
    column: str
    found: Problem | ReadOnly | None


@dataclass(frozen=True)
class Verdict:
    status: Status
    #: Why it is read-only, or the first thing that blocks it.
    reason: str | None = None
    checks: tuple[TargetCheck, ...] = ()
    #: Blocked until a person names the column: lineage could not.
    untraced: bool = False
    #: Synced tables the value is derived from, for grouping a target-less field.
    upstream: tuple[uuid.UUID, ...] = field(default_factory=tuple)

    @property
    def queued(self) -> bool:
        """Blocked only by a permission, a reconnect or an unnamed column: edits are queued."""
        return self.status == "blocked" and all_queue(check.found for check in self.checks)


class SourceTables:
    """Synced tables with their connection and login, loaded in as few queries as needed."""

    def __init__(self, session: Session, project_id: uuid.UUID):
        self.session = session
        self.project_id = project_id
        self.rows: dict[uuid.UUID, Any] = {}
        self._loaded: set[uuid.UUID] = set()
        self._checks: dict[tuple[uuid.UUID, str, str], Problem | ReadOnly | None] = {}

    def load(self, ids: set[uuid.UUID]) -> None:
        missing = ids - self._loaded
        if missing:
            self.rows.update(source_tables(self.session, self.project_id, missing))
            self._loaded |= missing

    def get(self, table_id: uuid.UUID) -> Any:
        if table_id not in self._loaded:
            self.load({table_id})
        return self.rows.get(table_id)

    def check(self, table_id: uuid.UUID, column: str, conflict: str) -> Problem | ReadOnly | None:
        """``check_target`` once per cell kind: shared-sheet lineage repeats the same columns."""
        key = (table_id, column, conflict)
        if key not in self._checks:
            self._checks[key] = check_target(self.get(table_id), column, conflict)
        return self._checks[key]


def _upstream_events(lineage: Lineage, tables: SourceTables, table_id: uuid.UUID) -> bool:
    """Whether the value is built from records of past events (emails, calls, messages)."""
    synced = lineage.synced_upstream(table_id)
    tables.load({table.id for table in synced})
    for table in synced:
        row = tables.get(table.id)
        columns = [c.get("name") for c in (row.columns if row is not None else None) or []]
        found = check_target(row, str(columns[0]) if columns else "", "lodge_wins")
        if isinstance(found, ReadOnly) and found.reason == EVENT_REASON:
            return True
    return False


def verdict(
    lineage: Lineage,
    tables: SourceTables,
    mapping: TabularOntologyMapping,
    property_name: str,
    column: str,
    settings: WritebackSettings,
) -> Verdict | None:
    """``None`` when the property is Lodge's own: no synced source to reach."""
    targets = property_targets(lineage, mapping, property_name, column, settings)
    if targets.lodge_owned:
        return None
    upstream = tuple(table.id for table in lineage.synced_upstream(mapping.datatable_id))
    if targets.read_only is not None:
        if targets.untraced and _upstream_events(lineage, tables, mapping.datatable_id):
            # Built from emails, calls or messages in a way lineage cannot follow.
            return Verdict("read_only", EVENT_REASON, upstream=upstream)
        if targets.untraced:
            # Blocked until a person names the column: edits wait for it, like a permission.
            return Verdict("blocked", targets.read_only, untraced=True, upstream=upstream)
        return Verdict("read_only", targets.read_only, upstream=upstream)
    tables.load(set(targets.columns))
    checks = tuple(
        TargetCheck(table_id, name, tables.check(table_id, name, settings.conflict))
        for table_id, names in targets.columns.items()
        for name in names
    )
    # Lineage names candidate columns; the edit goes to the one cell that holds
    # the value. A candidate Lodge can never change (a calendar's name beside
    # the event title) is not where the value is written, so only when every
    # candidate is read-only is the field. A write that does reach a read-only
    # cell is still refused when it is planned.
    read_only = [check.found for check in checks if isinstance(check.found, ReadOnly)]
    if read_only and len(read_only) == len(checks):
        return Verdict("read_only", read_only[0].reason, checks, upstream=upstream)
    checks = tuple(check for check in checks if not isinstance(check.found, ReadOnly))
    problems = [check.found for check in checks if isinstance(check.found, Problem)]
    if problems:
        return Verdict("blocked", problems[0].reason, checks, upstream=upstream)
    return Verdict("writes", None, checks, upstream=upstream)


#: Why a mapping's fields are locked when its write-back settings cannot be read.
INVALID_SETTINGS = "This mapping's write-back settings are invalid."


@dataclass(frozen=True)
class MappedVerdict:
    """One mapped property's verdict; ``found`` is None for a Lodge-owned property."""

    mapping: TabularOntologyMapping
    entity_type: str
    property_name: str
    found: Verdict | None
    #: The mapping's write-back settings could not be read: every edit is refused.
    invalid: bool


def mapped_verdicts(
    session: Session,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    chosen: list[tuple[TabularOntologyMapping, dict[str, str]]],
) -> tuple[SourceTables, list[MappedVerdict]]:
    """The verdict of every (mapping, property -> column) chosen, sharing one lineage read."""
    lineage = Lineage(session, project_id, tenant_id)
    tables = SourceTables(session, project_id)
    if not chosen:
        return tables, []
    lineage.load_upstream({mapping.datatable_id for mapping, _ in chosen})
    tables.load(
        {
            table_id
            for mapping, _ in chosen
            for table_id in {mapping.datatable_id, *lineage.upstream(mapping.datatable_id)}
        }
    )
    found: list[MappedVerdict] = []
    for mapping, mapped in chosen:
        entity_type = str((mapping.mapping_config or {}).get("entity_type") or "")
        try:
            settings, invalid = parse_settings(mapping.source_writeback), False
        except SourceWritebackSettingsError:
            settings, invalid = WritebackSettings(), True
        for name, column in sorted(mapped.items()):
            found.append(
                MappedVerdict(
                    mapping,
                    entity_type,
                    name,
                    verdict(lineage, tables, mapping, name, column, settings),
                    invalid,
                )
            )
    return tables, found


def edit_locks(
    session: Session,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    mappings: list[TabularOntologyMapping],
) -> dict[tuple[str, str], str]:
    """Why each (entity type, property) cannot be edited in Lodge now.

    An edit is refused when any source it came from cannot take it, so one
    locked mapping locks the property. A property waiting only on a
    permission, a reconnect or a column to pick is not locked: its edits are queued. A
    read-only reason outranks a blocked one: a setting can be fixed, a
    computed column can never be written.
    """
    _, found = mapped_verdicts(
        session, project_id, tenant_id, [(m, mapped_properties(m)) for m in mappings]
    )
    locks: dict[tuple[str, str], tuple[int, str]] = {}
    for item in found:
        if item.found is None:
            continue
        if item.invalid:
            rank, reason = 1, INVALID_SETTINGS
        elif item.found.status == "writes" or item.found.queued:
            continue
        else:
            rank = 2 if item.found.status == "read_only" else 1
            reason = item.found.reason or INVALID_SETTINGS
        key = (item.entity_type, item.property_name)
        if key not in locks or rank > locks[key][0]:
            locks[key] = (rank, reason)
    return {key: reason for key, (_, reason) in locks.items()}


def project_edit_locks(session: Session, project: Any) -> dict[tuple[str, str], str]:
    """Why each (entity type, property) of the project cannot be edited in Lodge now."""
    m = TabularOntologyMapping
    mappings = list(
        session.exec(
            select(m).where(
                m.project_id == project.id, m.status == "active", branch_scope_clause(m)
            )
        ).all()
    )
    return edit_locks(session, project.id, project.tenant_id, mappings)


def entity_edit_locks(
    session: Session,
    *,
    entity_ids: list[uuid.UUID],
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
) -> dict[str, str]:
    """Why each of an entity's source-backed properties cannot be edited, by property."""
    contribution = EntityTabularContribution
    m = TabularOntologyMapping
    mapping_ids = session.exec(
        select(contribution.mapping_id)
        .where(
            col(contribution.entity_id).in_(entity_ids),
            col(contribution.tenant_id).is_not_distinct_from(tenant_id),
            col(contribution.project_id) == project_id,
            col(contribution.relationship_id).is_(None),
            col(contribution.error).is_(None),
        )
        .distinct()
    ).all()
    if not mapping_ids:
        return {}
    mappings = list(
        session.exec(
            select(m).where(
                col(m.id).in_(list(mapping_ids)), m.status == "active", branch_scope_clause(m)
            )
        ).all()
    )
    return {
        name: reason
        for (_, name), reason in edit_locks(session, project_id, tenant_id, mappings).items()
    }


__all__ = [
    "INVALID_SETTINGS",
    "MappedVerdict",
    "SourceTables",
    "Status",
    "TargetCheck",
    "Verdict",
    "edit_locks",
    "entity_edit_locks",
    "mapped_verdicts",
    "project_edit_locks",
    "verdict",
]
