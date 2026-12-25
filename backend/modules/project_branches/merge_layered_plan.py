"""What a layered merge changes, read from the changes instead of the branch.

A layered merge (docs/architecture/project-branch-layered-main.md) makes a branch Main by
one ``project_main_members`` row. Every branch-labelled row of a layered table
is then Main, so the merge writes only what must not become Main (the
residual) and what must land somewhere else (copy-on-write edits and their
facts, deletions). This module names those sets and reads them through
indexes that are bounded by the changes:

- the unsettled ledger rows (``ix_project_branch_changes_unsettled``);
- copy-on-write working copies of any status
  (``ix_project_branch_changes_working_copies``);
- the commit entries a merge applies one by one (``per_change_only`` tree
  reads over ``ix_project_branch_commit_entries_*per_change``);
- facts a branch wrote on rows it did not copy (the foreign-target registry).

The pre-flip batches commit between batches, and a worker may resume a run on
another connection, so nothing here lives in a temporary table: each batch
re-reads its slice from these durable sources. What a resumed run cannot
re-derive (the residual branch, the stages done, the rebase cursor and the
rows a rebase must not undo) is kept in the run report under ``layered``.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field
from functools import cache
from typing import Any

from sqlalchemy import PrimaryKeyConstraint, UniqueConstraint, bindparam, text
from sqlalchemy.dialects.postgresql import ARRAY, UUID
from sqlmodel import Session, SQLModel, col, select

from backend.core.project_branches.merge_classes import (
    LAYERED_TABLES,
    MAIN_NAMESPACE_ID,
    MERGE_IN_PLACE_TABLES,
)
from backend.migrations.foreign_target_triggers import ForeignTargetColumn
from backend.models.project_branches import (
    WORKING_COPY_SQL,
    ProjectBranchCommit,
    ProjectBranchMergeRun,
)
from backend.modules.project_branches.commit_tree import commit_tree
from backend.modules.project_branches.foreign_target_triggers import (
    derived_foreign_target_columns,
)

#: Rows per pre-flip batch statement.
BATCH_SIZE = 5_000
GRAPH_TABLES = {"entity": "entities", "relationship": "entity_relationships"}
#: Time-series publications are promoted per mapping, never per fact.
MAPPING_TABLES = frozenset(
    {
        "entity_timeseries_source_refs",
        "entity_timeseries_property_definitions",
        "entity_timeseries_source_ref_coverage",
    }
)
LINEAGE_TABLES = ("asset_edges", "asset_unit_provenance")
# Spelled exactly as the partial index predicate so the planner can use it.
UNSETTLED_SQL = (
    "(committed_fingerprint IS NULL OR after_fingerprint IS DISTINCT FROM committed_fingerprint)"
)
STAGES = (
    "evict_registry",
    "evict_residual",
    "move_ledger",
    "evict_foreign_lineage",
    "rebase",
    "promote_graph_revisions",
)
#: Pre-flip stages that move rows the merge does not take off the branch.
RESIDUAL_STAGES = ("evict_registry", "evict_residual", "evict_foreign_lineage")
_UUIDS = ARRAY(UUID(as_uuid=True))


@dataclass(frozen=True)
class RebasedFact:
    """A fact the merge moves from a copy-on-write working copy to its Main row.

    ``twin`` names the columns that, with the target unless ``match_target``
    is false, identify the Main row the rebased fact replaces; ``None`` means
    it replaces nothing. ``branch_row_id`` is the primary-key column that tells
    one branch's rows apart (they share every other key column), which the
    rebase records for the restore.
    """

    table: str
    column: str
    kind: str
    twin: tuple[str, ...] | None
    match_target: bool = True
    branch_row_id: str = "id"

    def same_row_sql(self, left: str, right: str) -> str:
        """SQL: ``left`` and ``right`` are the same row of ``table`` (its primary key)."""

        key = SQLModel.metadata.tables[self.table].primary_key.columns
        return " AND ".join(f"{left}.{column.name} = {right}.{column.name}" for column in key)


_CONTRIBUTION_KEY = (
    "tenant_id",
    "project_id",
    "source_asset_kind",
    "source_asset_id",
    "write_scope",
    "contribution_key",
)
REBASED_FACTS: tuple[RebasedFact, ...] = (
    RebasedFact("ontology_object_states", "entity_id", "entity", ()),
    RebasedFact("entity_profiles", "entity_id", "entity", ()),
    RebasedFact("entity_embeddings", "entity_id", "entity", ("model_version",)),
    RebasedFact("entity_identifier_claims", "entity_id", "entity", None),
    RebasedFact(
        "ontology_entity_contributions",
        "canonical_entity_id",
        "entity",
        _CONTRIBUTION_KEY,
        match_target=False,
    ),
    RebasedFact(
        "entity_document_contributions", "entity_id", "entity", ("tenant_id", "document_id")
    ),
    RebasedFact(
        "entity_document_contributions",
        "relationship_id",
        "relationship",
        ("tenant_id", "document_id"),
    ),
    RebasedFact("ontology_property_provenance", "entity_id", "entity", None),
    RebasedFact("ontology_property_provenance", "relationship_id", "relationship", None),
    RebasedFact("ontology_property_values", "entity_id", "entity", ("property_name",)),
    RebasedFact("ontology_property_values", "relationship_id", "relationship", ("property_name",)),
    RebasedFact("entity_geo_positions", "entity_id", "entity", ()),
    # A mapping finds the entity a source row resolved to through its tabular
    # contribution, and a relationship mapping finds its target the same way.
    # Left with the evicted copy, the row resolves to nothing on Main and every
    # later run drops the relationships that target it.
    RebasedFact("entity_tabular_contributions", "entity_id", "entity", ("mapping_id", "row_key")),
    RebasedFact(
        "entity_tabular_contributions",
        "relationship_id",
        "relationship",
        ("mapping_id", "row_key", "relationship_key"),
    ),
    RebasedFact(
        "entity_timeseries_observations",
        "entity_id",
        "entity",
        ("property_name", "deduplication_key"),
    ),
    RebasedFact(
        "entity_timeseries_property_refs",
        "entity_id",
        "entity",
        ("property_name", "mapping_id", "identity_filter_key"),
    ),
    RebasedFact(
        "ontology_relationship_contributions",
        "relationship_id",
        "relationship",
        _CONTRIBUTION_KEY,
        match_target=False,
    ),
    RebasedFact(
        "tabular_relationship_assertions",
        "relationship_id",
        "relationship",
        ("assertion_id",),
        branch_row_id="assertion_id",
    ),
)
REBASED_COLUMNS = frozenset((fact.table, fact.column) for fact in REBASED_FACTS)


def fact_columns() -> tuple[ForeignTargetColumn, ...]:
    """Every layered fact column that makes a row follow an entity or relationship."""

    return tuple(
        column for column in derived_foreign_target_columns() if column.table not in MAPPING_TABLES
    )


def label_assignments(table: str, param: str) -> str:
    """``SET`` list that moves a row of ``table`` to the branch bound to ``:param``."""

    namespace = LAYERED_TABLES[table].namespace_column
    extra = f", {namespace} = :{param}" if namespace else ""
    return f"project_branch_id = :{param}{extra}"


def main_label_assignments(table: str) -> str:
    """``SET`` list that labels a row of ``table`` Main (no branch, Main's namespace)."""

    namespace = LAYERED_TABLES[table].namespace_column
    extra = f", {namespace} = '{MAIN_NAMESPACE_ID}'::uuid" if namespace else ""
    return f"project_branch_id = NULL{extra}"


def key_match(
    left: str, right: str, table: str, columns: Iterable[str], *, not_null: Iterable[str] = ()
) -> str:
    """SQL matching rows ``left`` and ``right`` of ``table`` on ``columns``, NULL equal to NULL.

    A column that cannot be NULL (the schema says so, or ``not_null`` names it
    because the statement already equates it with a non-NULL value) is matched
    with ``=``, which an index or a hash join can drive. ``IS NOT DISTINCT
    FROM`` is kept for nullable columns only: it is neither indexable nor
    hashable, so a key spelled with it throughout joins by nested loop over the
    whole table (every property value, even for a registry with no targets).
    """

    schema = SQLModel.metadata.tables[table].c
    known = set(not_null)
    return " AND ".join(
        f"{left}.{name} = {right}.{name}"
        if name in known or not schema[name].nullable
        else f"{left}.{name} IS NOT DISTINCT FROM {right}.{name}"
        for name in columns
    )


@cache
def leads_an_index(table: str, column: str) -> bool:
    """Whether an index of ``table`` (per the models) can look rows up by ``column`` alone."""

    schema = SQLModel.metadata.tables[table]
    for index in schema.indexes:
        first = next(iter(index.expressions), None)
        where = index.dialect_options["postgresql"].get("where")
        if getattr(first, "name", None) == column and (
            where is None or str(where) == f"{column} IS NOT NULL"
        ):
            return True
    return any(
        constraint.columns and next(iter(constraint.columns)).name == column
        for constraint in schema.constraints
        if isinstance(constraint, (PrimaryKeyConstraint, UniqueConstraint))
    )


def probed_ctids(
    table: str, column: str, ids_param: str, *, branch_param: str = "branch", where: str = ""
) -> str:
    """SQL array of the ctids of branch rows of ``table`` whose ``column`` is in ``:ids_param``.

    One index probe per target id: ``OFFSET 0`` keeps the planner from turning
    the probes into a join it may cost as a sequential scan (in production one
    branch holds most time-series refs, estimated at ~800 per entity, so 5,000
    targets looked like a quarter of the table). The caller's
    ``ctid = ANY(...)`` is a TID scan of an array of unknown size. The branch
    is frozen while it merges, so no other writer moves a probed row before
    the statement updates it. ``where`` narrows the probed rows (alias
    ``hit``, with ``target.id`` in scope).
    """

    return (
        f"ARRAY(SELECT probe.ctid FROM unnest(:{ids_param}) AS target(id) "
        f"CROSS JOIN LATERAL (SELECT hit.ctid FROM {table} hit "
        f"WHERE hit.{column} = target.id AND hit.project_branch_id = :{branch_param}"
        f"{f' AND {where}' if where else ''} OFFSET 0) probe)"
    )


def is_in_place(table: str) -> bool:
    """Whether facts on untouched Main rows replace Main's only on a target-led key."""

    return table in MERGE_IN_PLACE_TABLES


@dataclass
class LayeredState:
    """The durable part of a layered merge, kept in ``run.report['layered']``."""

    residual_branch_id: uuid.UUID
    skipped: list[tuple[str, uuid.UUID]] = field(default_factory=list)
    done: list[str] = field(default_factory=list)
    rebase_after: tuple[str, uuid.UUID] | None = None
    # Branch rows that already pointed at a logical row before the rebase, per
    # table: undoing the rebase must leave them there.
    rebase_kept: dict[str, list[uuid.UUID]] = field(default_factory=dict)
    restored: bool = False
    # The oldest transaction readiness might not have seen (``xid8``): a Main
    # row whose version is at least this new is re-checked at the flip.
    readiness_xid: int | None = None
    # Handing the branch back: the restore steps finished, and the cursor of
    # the one in progress. Each restore batch commits with these.
    restoring: bool = False
    restore_done: list[str] = field(default_factory=list)
    restore_after: tuple[str, uuid.UUID] | None = None
    # The branch's identity-resolution head and Main's active revision at
    # readiness (``merge_graph_revisions``); None when nothing is promoted.
    graph_revisions: dict[str, Any] | None = None

    def as_json(self) -> dict[str, Any]:
        return {
            "residual_branch_id": str(self.residual_branch_id),
            "skipped": [[kind, str(row_id)] for kind, row_id in self.skipped],
            "done": list(self.done),
            "rebase_after": (
                None
                if self.rebase_after is None
                else [self.rebase_after[0], str(self.rebase_after[1])]
            ),
            "rebase_kept": {
                table: [str(row_id) for row_id in ids] for table, ids in self.rebase_kept.items()
            },
            "restored": self.restored,
            "readiness_xid": self.readiness_xid,
            "restoring": self.restoring,
            "restore_done": list(self.restore_done),
            "restore_after": (
                None
                if self.restore_after is None
                else [self.restore_after[0], str(self.restore_after[1])]
            ),
            "graph_revisions": self.graph_revisions,
        }

    @classmethod
    def from_json(cls, raw: dict[str, Any]) -> LayeredState:
        after = raw.get("rebase_after")
        restore_after = raw.get("restore_after")
        return cls(
            residual_branch_id=uuid.UUID(raw["residual_branch_id"]),
            skipped=[(kind, uuid.UUID(row_id)) for kind, row_id in raw.get("skipped", [])],
            done=list(raw.get("done", [])),
            rebase_after=None if not after else (after[0], uuid.UUID(after[1])),
            rebase_kept={
                table: [uuid.UUID(row_id) for row_id in ids]
                for table, ids in (raw.get("rebase_kept") or {}).items()
            },
            restored=bool(raw.get("restored")),
            readiness_xid=raw.get("readiness_xid"),
            restoring=bool(raw.get("restoring")),
            restore_done=list(raw.get("restore_done", [])),
            restore_after=(
                None if not restore_after else (restore_after[0], uuid.UUID(restore_after[1]))
            ),
            graph_revisions=raw.get("graph_revisions"),
        )


def load_state(run: ProjectBranchMergeRun) -> LayeredState | None:
    raw = (run.report or {}).get("layered")
    return LayeredState.from_json(raw) if raw else None


def save_state(session: Session, run: ProjectBranchMergeRun, state: LayeredState) -> None:
    run.report = {**(run.report or {}), "layered": state.as_json()}
    session.add(run)


def unfinished_state(
    session: Session, branch_id: uuid.UUID
) -> tuple[ProjectBranchMergeRun, LayeredState] | None:
    """The newest merge run of ``branch_id`` whose pre-flip work is still applied."""

    runs = session.exec(
        select(ProjectBranchMergeRun)
        .where(ProjectBranchMergeRun.branch_id == branch_id)
        .where(ProjectBranchMergeRun.action == "merge")
        .order_by(col(ProjectBranchMergeRun.created_at).desc())
        .limit(5)
    ).all()
    for run in runs:
        state = load_state(run)
        if state is not None and not state.restored and "flip" not in state.done:
            return run, state
    return None


def unsettled_batch(
    session: Session, branch_id: uuid.UUID, after: tuple[str, uuid.UUID] | None
) -> list[tuple[str, uuid.UUID]]:
    """The next unsettled ledger resources (not deletions) in key order."""

    cursor = "AND (resource_kind, resource_id) > (:after_kind, :after_id)" if after else ""
    return [
        (kind, row_id)
        for kind, row_id in session.execute(
            text(
                f"""
                SELECT resource_kind, resource_id FROM project_branch_changes
                WHERE branch_id = :branch AND {UNSETTLED_SQL}
                  AND change_type <> 'deleted' {cursor}
                ORDER BY resource_kind, resource_id LIMIT :limit
                """
            ),
            {
                "branch": branch_id,
                "after_kind": after[0] if after else None,
                "after_id": after[1] if after else None,
                "limit": BATCH_SIZE,
            },
        )
    ]


@dataclass(frozen=True)
class WorkingCopy:
    kind: str
    working_id: uuid.UUID
    logical_id: uuid.UUID
    committed: bool


def working_copy_batch(
    session: Session,
    branch_id: uuid.UUID,
    commit: ProjectBranchCommit,
    after: tuple[str, uuid.UUID] | None,
    skipped: set[tuple[str, uuid.UUID]],
) -> list[WorkingCopy]:
    """The next live graph working copies of ``branch_id``, marked committed or not."""

    cursor = "AND (resource_kind, resource_id) > (:after_kind, :after_id)" if after else ""
    rows = session.execute(
        text(
            f"""
            SELECT resource_kind, resource_id, logical_resource_id
            FROM project_branch_changes
            WHERE branch_id = :branch AND resource_kind IN ('entity', 'relationship')
              AND {WORKING_COPY_SQL} AND change_type <> 'deleted' {cursor}
            ORDER BY resource_kind, resource_id LIMIT :limit
            """
        ),
        {
            "branch": branch_id,
            "after_kind": after[0] if after else None,
            "after_id": after[1] if after else None,
            "limit": BATCH_SIZE,
        },
    ).all()
    if not rows:
        return []
    committed = {
        (kind, row_id)
        for kind, row_id, change_type in commit_tree(
            session,
            commit,
            columns=("resource_kind", "resource_id", "change_type"),
            keys=[(kind, working_id) for kind, working_id, _logical in rows],
        )
        if change_type != "deleted"
    }
    return [
        WorkingCopy(
            kind,
            working_id,
            logical_id,
            (kind, working_id) in committed and (kind, working_id) not in skipped,
        )
        for kind, working_id, logical_id in rows
    ]


def uuid_array(name: str) -> Any:
    return bindparam(name, type_=_UUIDS)


__all__ = [
    "BATCH_SIZE",
    "GRAPH_TABLES",
    "LINEAGE_TABLES",
    "MAPPING_TABLES",
    "REBASED_COLUMNS",
    "REBASED_FACTS",
    "STAGES",
    "UNSETTLED_SQL",
    "LayeredState",
    "RebasedFact",
    "WorkingCopy",
    "fact_columns",
    "is_in_place",
    "key_match",
    "label_assignments",
    "main_label_assignments",
    "leads_an_index",
    "load_state",
    "probed_ctids",
    "save_state",
    "unfinished_state",
    "unsettled_batch",
    "uuid_array",
    "working_copy_batch",
]
