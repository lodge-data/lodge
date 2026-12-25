"""What a cached read may be served against: the data version and caller invariance.

One statement answers both, so a cache hit pays one round trip:

* the project's **data version**, ``(max(id), count(*))`` over its
  ``read_cache_changes`` rows in a single scan, which every committed write to a
  active input table moves (``read_cache/versioned_inputs.py``; the migration
  installer remains frozen in ``backend/migrations/read_version_triggers.py``);
* whether the response can differ between callers, from the predicate the access
  layer owns (``modules/permissions/data_access/caller_dependence``);
* the inputs of a read the version log cannot see, as ``FenceExtension`` columns
  the read's surface supplies (a cohort read's summary sources,
  ``modules/ontology/timeseries/summary_sources``), read in the same statement.

A response is **caller-invariant** exactly when that predicate finds nothing, the
triggers that version the inputs are installed, and the reading transaction has
not itself written a versioned table (its own uncommitted writes are visible to
it and share one log row with the writes still to come). Only then can one
caller's bytes be another's. Everything else is computed per request, as before.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Row, text
from sqlalchemy.sql.elements import TextClause
from sqlmodel import Session

from backend.core.authz.capabilities import Capability
from backend.migrations.read_version_triggers import (
    POINTER_TABLES,
    RELATIONSHIP_VERSIONED_TABLES,
    TRIGGER_PREFIX,
)
from backend.modules.ontology.read_cache.versioned_inputs import (
    VERSIONED_TABLES,
    installed_trigger_count,
)
from backend.modules.permissions.data_access.caller_dependence import (
    CALLER_DEPENDENCE_REASONS,
    RELATIONSHIP_DEPENDENCE_COLUMNS,
    RELATIONSHIP_DEPENDENCE_REASONS,
    SCANNING_COLUMNS,
    caller_dependence_select,
)

#: Capabilities that converted access rules grant scope keys from. Callers are keyed
#: by which of them they hold, so the key separates them even though an invariant
#: response (a project with no access tuples) ignores them.
POLICY_CAPABILITIES: tuple[str, ...] = (
    Capability.ONTOLOGY_DATA_READ,
    Capability.ONTOLOGY_RESTRICTED_READ,
    Capability.ONTOLOGY_SENSITIVE_READ,
    Capability.ONTOLOGY_SUBJECT_SCOPE_BYPASS,
)


#: Probe column and reason for a project whose types or links name another project
#: (``caller_dependence``). Such a project's reads can return the other project's
#: records. The fence proves invariance and data version for the project alone, so
#: those reads are computed on every request: bytes stored for one caller may not be
#: served to another when the other project's access rules differ, and its writes
#: would not move this project's data version.
CROSS_PROJECT_COLUMN = "cross_project_links"
CROSS_PROJECT_REASON = CALLER_DEPENDENCE_REASONS[CROSS_PROJECT_COLUMN]


@dataclass(frozen=True)
class FenceExtension:
    """An input of a read the version log cannot see, read by the fence probe itself.

    ``columns`` are extra select-list expressions of the probe, each aliased with a
    name the extension owns; they may bind ``:project_id`` and their own
    ``parameters``. ``fence`` turns the probe row into this input's component of
    the response fence, or ``None`` when nothing fences it (the read is then not
    cached). ``name`` labels the input.
    """

    name: str
    columns: str
    parameters: Mapping[str, object]
    fence: Callable[[Row[Any]], str | None]


_probes: dict[tuple[bool, tuple[tuple[str, str], ...]], TextClause] = {}


def _probe(*, relationships: bool, extensions: Sequence[FenceExtension]) -> TextClause:
    # Keyed by the SQL itself: two extensions sharing a name can never share a probe.
    key = (relationships, tuple((extension.name, extension.columns) for extension in extensions))
    probe = _probes.get(key)
    if probe is not None:
        return probe
    extra = "".join(f",{extension.columns}" for extension in extensions)
    probe = text(
        f"""
    SELECT version.top, version.changes,
      EXISTS (
        SELECT 1 FROM read_cache_changes
        WHERE project_id = :project_id
          AND xact_id = (pg_current_xact_id_if_assigned()::text)::bigint
      ) AS own_writes,
      {caller_dependence_select(relationships=relationships, skip=SCANNING_COLUMNS)}
      {extra}
    FROM (
      SELECT coalesce(max(id), 0) AS top, count(*) AS changes
      FROM read_cache_changes WHERE project_id = :project_id
    ) version
    """
    )
    _probes[key] = probe
    return probe


_SCANNING_PROBES = {
    column: text(f"SELECT {RELATIONSHIP_DEPENDENCE_COLUMNS[column]}") for column in SCANNING_COLUMNS
}
#: Answers of the scanning probes by (project, column, data version). Any write to the
#: table moves the data version, so an entry is exact for as long as its key is current.
_MEMO_LIMIT = 4096
_scanned: dict[tuple[uuid.UUID, str, str], bool] = {}


def _scanning_probe(
    session: Session, project_id: uuid.UUID, column: str, version: str, *, remember: bool
) -> bool:
    key = (project_id, column, version)
    cached = _scanned.get(key)
    if cached is not None:
        return cached
    answer = bool(session.execute(_SCANNING_PROBES[column], {"project_id": project_id}).scalar())
    if remember:
        if len(_scanned) >= _MEMO_LIMIT:
            _scanned.clear()
        _scanned[key] = answer
    return answer


_TRIGGER_COUNT = text(
    f"SELECT count(*) FROM pg_trigger WHERE tgname LIKE '{TRIGGER_PREFIX}\\_%' "
    "AND tgenabled IN ('O', 'A') AND tgrelid::regclass::text = ANY(:tables)"
)
#: The installed-trigger check changes only by DDL, so a process asks once a minute.
_TRIGGER_CHECK_SECONDS = 60.0
_triggers_checked_at = -_TRIGGER_CHECK_SECONDS
_triggers_installed = False
_relationship_triggers_checked_at = -_TRIGGER_CHECK_SECONDS
_relationship_triggers_installed = False


def _installed(session: Session, *, relationships: bool) -> bool:
    family = RELATIONSHIP_VERSIONED_TABLES if relationships else VERSIONED_TABLES
    tables = [spec.table for spec in family]
    if not relationships:
        tables += [spec.table for spec in POINTER_TABLES]
    count = int(session.execute(_TRIGGER_COUNT, {"tables": tables}).scalar_one())
    return count >= installed_trigger_count(relationships=relationships)


def triggers_installed(session: Session, *, relationships: bool = False) -> bool:
    """Whether every trigger of the version family is installed and enabled.

    A read that returns relationships depends on the relationship family as well; a
    read that does not is unaffected by a database that has not installed it yet.
    """

    global _triggers_checked_at, _triggers_installed
    global _relationship_triggers_checked_at, _relationship_triggers_installed
    now = time.monotonic()
    if now - _triggers_checked_at >= _TRIGGER_CHECK_SECONDS:
        _triggers_installed = _installed(session, relationships=False)
        _triggers_checked_at = now
    if not relationships:
        return _triggers_installed
    if now - _relationship_triggers_checked_at >= _TRIGGER_CHECK_SECONDS:
        _relationship_triggers_installed = _installed(session, relationships=True)
        _relationship_triggers_checked_at = now
    return _triggers_installed and _relationship_triggers_installed


@dataclass(frozen=True)
class ReadFence:
    """The project's data version and what could make a read caller-dependent."""

    top: int
    changes: int
    triggers_installed: bool
    own_writes: bool
    #: Probe columns that found a caller-dependent rule.
    dependent: tuple[str, ...]
    #: Each requested ``FenceExtension``'s component, in request order.
    extensions: tuple[str | None, ...] = ()

    @property
    def data_version(self) -> str:
        return f"{self.top}.{self.changes}"

    @property
    def extension_fence(self) -> str | None:
        """The extensions' components as one string; ``None`` if any input is unfenced."""

        if any(component is None for component in self.extensions):
            return None
        return ";".join(component for component in self.extensions if component is not None)

    @property
    def invariant(self) -> bool:
        return self.triggers_installed and not self.own_writes and not self.dependent

    @property
    def dependent_reasons(self) -> tuple[str, ...]:
        """Why a response may differ between callers; empty when it cannot."""

        reasons = [
            {
                **CALLER_DEPENDENCE_REASONS,
                **RELATIONSHIP_DEPENDENCE_REASONS,
            }[column]
            for column in self.dependent
        ]
        if not self.triggers_installed:
            reasons.append("version triggers not installed")
        if self.own_writes:
            reasons.append("uncommitted writes in this transaction")
        return tuple(reasons)


def read_fence(
    session: Session,
    *,
    project_id: uuid.UUID,
    entity_type: str | None,
    relationships: bool = False,
    extensions: Sequence[FenceExtension] = (),
) -> ReadFence:
    """The fence of a read; ``relationships`` is true for one that returns relationships.

    ``extensions`` are inputs the version log cannot see; the same statement reads
    them (``ReadFence.extensions``).
    """

    parameters: dict[str, object] = {
        "project_id": project_id,
        # Blank is no type, which the probe reads as every type.
        "entity_type": (entity_type or "").strip() or None,
    }
    for extension in extensions:
        for name, value in extension.parameters.items():
            if name in parameters and parameters[name] != value:
                raise ValueError(f"fence extension {extension.name!r} rebinds :{name}")
            parameters[name] = value
    probe = _probe(relationships=relationships, extensions=extensions)
    row = session.execute(probe, parameters).one()
    version = f"{int(row.top)}.{int(row.changes)}"
    own_writes = bool(row.own_writes)
    dependent = [column for column in CALLER_DEPENDENCE_REASONS if getattr(row, column)]
    if relationships:
        dependent += [
            column
            for column in RELATIONSHIP_DEPENDENCE_REASONS
            if column in SCANNING_COLUMNS
            and _scanning_probe(session, project_id, column, version, remember=not own_writes)
        ]
        dependent += [
            column
            for column in RELATIONSHIP_DEPENDENCE_REASONS
            if column not in SCANNING_COLUMNS and getattr(row, column)
        ]
    return ReadFence(
        top=int(row.top),
        changes=int(row.changes),
        triggers_installed=triggers_installed(session, relationships=relationships),
        own_writes=own_writes,
        dependent=tuple(dependent),
        extensions=tuple(extension.fence(row) for extension in extensions),
    )


def capability_class(capabilities: frozenset[str] | set[str]) -> tuple[str, ...]:
    """Which of the policy-deciding capabilities a caller holds."""

    return tuple(str(name) for name in POLICY_CAPABILITIES if name in capabilities)


__all__ = [
    "POLICY_CAPABILITIES",
    "ReadFence",
    "FenceExtension",
    "capability_class",
    "read_fence",
    "triggers_installed",
]
