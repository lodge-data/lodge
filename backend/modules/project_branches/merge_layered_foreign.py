"""Facts a branch wrote on Main rows it did not copy: promoted, as the source of record.

A branch may write a fact (a claim, a profile, an embedding, ...) on an entity
or relationship that Main owns without copying that row first. The
foreign-target registry (``foreign_targets``) lists those targets per table.
A layered merge makes the branch's rows Main by membership, so such a fact is
promoted by leaving it labelled with the branch; this module resolves what it
would otherwise duplicate (docs/architecture/project-branch-layered-main.md, D1):

- **Branch wins** in a table with a unique natural key (``POLICY_REPLACE``):
  the Main row with the same key as a branch fact is deleted in the flip
  (:func:`promote_foreign_facts`), so the branch value replaces Main's (I2).
- **Evidence is appended** in a multi-valued table without one
  (``POLICY_APPEND``): a branch row whose content equals a Main row on the
  same target is evicted to the residual branch before the flip
  (:func:`evict_duplicate_evidence`); distinct evidence stays and becomes Main.
  ``EVIDENCE_CONTENT`` defines content per table.
- In the merge-in-place tables (``POLICY_IN_PLACE``) only a unique key led by
  the target is replaced.

Lineage is not a registry fact: lineage recorded on untouched Main resources still stays
behind (``merge_layered_batches.evict_foreign_lineage``).

Every statement starts from the registry and reaches the fact tables through
their target indexes, so the work is O(registry entries), never O(table).
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field
from functools import cache

from sqlalchemy import text
from sqlmodel import Session, SQLModel

from backend.core.ontology.branch_visibility import main_owned_sql
from backend.core.project_branches.merge_classes import LAYERED_TABLES
from backend.migrations.foreign_target_triggers import REGISTRY_TABLE, ForeignTargetColumn
from backend.models.project_branches import ProjectBranch
from backend.modules.project_branches.adoption_triggers import AdoptionKey, layered_adoption_keys
from backend.modules.project_branches.merge_layered_plan import (
    BATCH_SIZE,
    LayeredState,
    fact_columns,
    is_in_place,
    key_match,
    label_assignments,
    probed_ctids,
    uuid_array,
)
from backend.modules.project_branches.merge_layered_progress import (
    StatementDone,
    ignore,
    rowcount,
)

POLICY_IN_PLACE = "in_place"
POLICY_REPLACE = "replace"
POLICY_APPEND = "append"


def _json_without(column: str, keys: tuple[str, ...]) -> str:
    """``{row}.column`` without per-run ``keys`` (only an object has keys to drop)."""

    dropped = "ARRAY[" + ", ".join(f"'{key}'" for key in keys) + "]"
    return (
        f"CASE WHEN jsonb_typeof({{row}}.{column}) = 'object' "
        f"THEN {{row}}.{column} - {dropped} ELSE {{row}}.{column} END"
    )


@dataclass(frozen=True)
class EvidenceContent:
    """What makes two rows of an evidence table the same evidence.

    Every column is content except ``bookkeeping`` (ids, labels, timestamps,
    and the run, materialization, contribution and transaction ids that differ
    per materialization of the same source) and the ``expressions`` columns,
    which are compared through their SQL templates over ``{row}`` (a JSON
    document without its per-run keys). A column a model adds later counts as
    content, so distinct evidence is never taken for a duplicate.
    """

    bookkeeping: frozenset[str]
    expressions: dict[str, str] = field(default_factory=dict)

    def columns(self, table: str) -> tuple[str, ...]:
        skipped = self.bookkeeping | set(self.expressions)
        return tuple(c.name for c in SQLModel.metadata.tables[table].c if c.name not in skipped)


_LABELS = frozenset({"id", "project_branch_id", "created_at", "updated_at"})
EVIDENCE_CONTENT: dict[str, EvidenceContent] = {
    # Whether a claim is revoked is content; when and by whom is not.
    "entity_identifier_claims": EvidenceContent(
        bookkeeping=_LABELS
        | {
            "revoked_by",
            "source_materialization_id",
            "projection_run_id",
            "ontology_entity_contribution_id",
            "entity_tabular_contribution_id",
        },
        expressions={
            "revoked_at": "({row}.revoked_at IS NULL)",
            "source_locator": _json_without("source_locator", ("source_transaction_id",)),
            "metadata_json": _json_without(
                "metadata_json",
                ("orphaned_projection_run_id", "tabular_contribution_id", "projection_run_id"),
            ),
        },
    ),
    "ontology_property_provenance": EvidenceContent(
        bookkeeping=_LABELS
        | {
            "materialization_run_id",
            "entity_tabular_contribution_id",
            "entity_document_contribution_id",
            "source_transaction_id",
            "projection_run_id",
        },
        expressions={
            "source_locator": _json_without(
                "source_locator", ("transaction_id", "source_transaction_id")
            ),
        },
    ),
}


@cache
def policy(table: str) -> str:
    """How a branch fact on an untouched Main row of ``table`` reaches Main."""

    if is_in_place(table):
        return POLICY_IN_PLACE
    if any(key.table == table for key in layered_adoption_keys()):
        return POLICY_REPLACE
    if table in EVIDENCE_CONTENT:
        return POLICY_APPEND
    raise LookupError(
        f"{table}: a registry fact table needs a unique key or an EvidenceContent "
        "(backend/modules/project_branches/merge_layered_foreign.py)"
    )


@cache
def twin_keys(column: ForeignTargetColumn) -> tuple[tuple[tuple[str, ...], tuple[str, ...]], ...]:
    """``(key columns, columns the fact must hold)`` identifying Main's twin of a fact.

    A merge-in-place table matches on a unique key led by the target.
    Elsewhere every unique key that includes the target counts; a table none
    of whose keys includes it (contributions, keyed by their source record) is
    matched on all its keys.
    """

    if policy(column.table) == POLICY_IN_PLACE:
        return tuple(
            (key, ()) for key in LAYERED_TABLES[column.table].unique_keys if key[0] == column.column
        )
    keys: list[AdoptionKey] = [k for k in layered_adoption_keys() if k.table == column.table]
    with_target = [key for key in keys if column.column in key.columns]
    return tuple((key.columns, key.present) for key in (with_target or keys))


def _registry_facts(column: ForeignTargetColumn) -> str:
    return (
        f"{REGISTRY_TABLE} registry, {column.table} fact WHERE registry.branch_id = :branch "
        "AND registry.table_name = :table AND registry.target_kind = :kind "
        f"AND fact.{column.column} = registry.target_id AND fact.project_branch_id = :branch"
    )


def registered_columns(session: Session, branch_id: uuid.UUID) -> list[ForeignTargetColumn]:
    """The fact columns with registered targets: one primary-key probe each, one statement."""

    columns = fact_columns()
    probes = " UNION ALL ".join(
        f"SELECT {index} WHERE EXISTS (SELECT 1 FROM {REGISTRY_TABLE} WHERE branch_id = :branch "
        f"AND table_name = '{column.table}' AND target_kind = '{column.kind}')"
        for index, column in enumerate(columns)
    )
    return [columns[index] for index in session.scalars(text(probes), {"branch": branch_id})]


def registry_target_batches(
    session: Session, branch_id: uuid.UUID, column: ForeignTargetColumn
) -> Iterator[list[uuid.UUID]]:
    """The registered targets of ``column`` in id order, ``BATCH_SIZE`` at a time."""

    after: uuid.UUID | None = None
    while targets := list(
        session.scalars(
            text(
                f"SELECT target_id FROM {REGISTRY_TABLE} WHERE branch_id = :branch "
                "AND table_name = :table AND target_kind = :kind "
                + ("AND target_id > :after " if after else "")
                + "ORDER BY target_id LIMIT :limit"
            ),
            {
                "branch": branch_id,
                "table": column.table,
                "kind": column.kind,
                "after": after,
                "limit": BATCH_SIZE,
            },
        )
    ):
        yield targets
        after = targets[-1]


def _delete_twins(
    session: Session,
    branch_id: uuid.UUID,
    columns: list[ForeignTargetColumn],
    done: StatementDone,
    *,
    tenant_scoped: bool,
) -> dict[str, int]:
    """Flip: delete the Main rows that promoted branch facts replace (branch wins).

    Runs before the member row exists, so ``main_owned_sql`` is Main without
    the merging branch. Each registry target reaches the branch fact through
    the target index and Main's twin through the unique key (``key_match``).
    ``tenant_scoped`` (the branch has a tenant, so its facts do) lets the key
    match ``tenant_id`` with ``=``: the contribution keys lead with it, and
    without it their twin is found by filtering the project's contributions.
    """

    counts: dict[str, int] = {}
    tenant = ("tenant_id",) if tenant_scoped else ()
    for column in columns:
        for key, present in twin_keys(column):
            # The registry target is not NULL, so neither is the fact's target column.
            matches = key_match(
                "main", "fact", column.table, key, not_null=(column.column, *tenant)
            )
            held = "".join(f" AND fact.{name} IS NOT NULL" for name in present)
            rows = rowcount(
                session.execute(
                    text(
                        f"DELETE FROM {column.table} main USING {_registry_facts(column)} "
                        f"AND main.id <> fact.id{held} AND {matches} "
                        f"AND {main_owned_sql('main', table=column.table)}"
                    ),
                    {"branch": branch_id, "table": column.table, "kind": column.kind},
                )
            )
            counts[column.table] = counts.get(column.table, 0) + rows
            done(f"flip.replaced_foreign.{column.table}.{column.column}", rows)
    return counts


def _same_content(table: str) -> str:
    """SQL: Main's row ``main`` holds the same evidence as the branch row ``hit``."""

    content = EVIDENCE_CONTENT[table]
    same = [key_match("main", "hit", table, content.columns(table))]
    same += [
        f"{expression.format(row='main')} IS NOT DISTINCT FROM {expression.format(row='hit')}"
        for expression in content.expressions.values()
    ]
    return " AND ".join(same)


def evict_duplicate_evidence(
    session: Session, branch: ProjectBranch, state: LayeredState, step: StatementDone
) -> int:
    """Pre-flip: evidence Main already holds on the same target stays behind.

    Walks each evidence table's registry targets in batches; per target, the
    branch rows are found through the target index and each is compared with
    Main's rows on the same target (the same index). Duplicates move to the
    residual branch, so ``restore_preflip`` hands them back like any eviction.
    The stage keeps its name, ``evict_registry``, so a run that recorded it
    before D1 resumes past it.
    """

    moved = 0
    for column in registered_columns(session, branch.id):
        if policy(column.table) != POLICY_APPEND:
            continue
        duplicate = (
            f"EXISTS (SELECT 1 FROM {column.table} main WHERE main.{column.column} = target.id "
            f"AND {_same_content(column.table)} "
            f"AND {main_owned_sql('main', table=column.table)})"
        )
        for targets in registry_target_batches(session, branch.id, column):
            probed = probed_ctids(column.table, column.column, "ids", where=duplicate)
            count = rowcount(
                session.execute(
                    text(
                        f"UPDATE {column.table} SET "
                        f"{label_assignments(column.table, 'residual')} "
                        f"WHERE ctid = ANY({probed}) AND project_branch_id = :branch"
                    ).bindparams(uuid_array("ids")),
                    {"branch": branch.id, "residual": state.residual_branch_id, "ids": targets},
                )
            )
            moved += count
            step("evict_registry", count)
    return moved


def promote_foreign_facts(
    session: Session, branch: ProjectBranch, done: StatementDone = ignore
) -> dict[str, int]:
    """Flip, before the member row: resolve what the promoted facts would duplicate.

    Only fact columns with registered targets are visited. Returns the Main
    rows deleted per table. The rebase registers the logical rows its facts
    move to, so twins of rebased facts are counted here too.
    """

    columns = registered_columns(session, branch.id)
    replaced = _delete_twins(
        session, branch.id, columns, done, tenant_scoped=branch.tenant_id is not None
    )
    return {table: rows for table, rows in replaced.items() if rows}


__all__ = [
    "POLICY_APPEND",
    "POLICY_IN_PLACE",
    "POLICY_REPLACE",
    "evict_duplicate_evidence",
    "policy",
    "promote_foreign_facts",
    "registered_columns",
]
