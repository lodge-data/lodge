"""Carry a merged branch's annotations of Main-visible assets to Main.

Annotations (avatars, tags, notes, custom field values, pins, bookmarks, the
agent's per-conversation context assets, a document workspace's attachments,
an asset's health metrics and quality rules and runs) describe an asset the
branch may or may not change. Writing one never enters the branch
change ledger, so the per-change promotion cannot see it: without this step
every annotation made on a branch stays with the branch at the merge and is
deleted by the purge, even when the asset it describes is Main's.

In the flip, after the per-change promotions (so a promoted asset is already
Main's), each annotation table's branch rows are promoted when their asset is
Main-visible:

- an id naming a working copy is re-pointed at its Main row (the branch's and
  its residual branch's ledgers, ``create_remap``); a branch route accepts
  either id, so both spellings can occur;
- rows the re-point makes duplicates of each other keep the newest;
- a Main row with the same natural key (the table's labelled unique key) is
  resolved by the table's policy: ``branch`` replaces Main's row (a picture,
  a note, a field value: the branch's is the newer edit, and a branch edits
  Main's in its own row), ``main`` keeps Main's and leaves the branch's with
  the branch (a tag or pin Main already has). A table without such a key
  (``append``) promotes every row.

An annotation of an asset that does not reach Main (uncommitted, excluded,
deleted) stays with the branch.

The branch's agent engagements (the stored plan of a guided build) move to Main
too, their open ``branch_merge`` gates cleared by the merge itself; an active
one is closed as abandoned when Main already runs an active engagement, since a
project has one active plan. Everything runs in the flip transaction, so a
failed merge rolls it back.

Each table and kind is planned (``plan_kind``) and then applied
(``apply_plan``). The repair of a member merged before these tables merged
(``merged_history``) keeps the plan across commits and applies it in id
windows, retroactively (``Retroactive``).
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlmodel import Session, SQLModel

from backend.core.ontology.branch_visibility import main_owned_sql
from backend.modules.assets import model_for
from backend.modules.project_branches.merge_annotation_tables import (
    ANNOTATION_TABLES,
    AnnotationTable,
    natural_key,
)
from backend.modules.project_branches.merge_layered_progress import StatementDone, rowcount
from backend.modules.project_branches.merge_layered_references import create_remap

_PLAN = "_merge_annotation_plan"


def asset_table(kind: str) -> str | None:
    """The table holding assets of ``kind``; None for a kind no model registers."""

    try:
        return str(model_for(kind).__table__.name)  # type: ignore[attr-defined]
    except (KeyError, ValueError):
        return None


@dataclass(frozen=True)
class Retroactive:
    """Promotion of a member merged before its tables were promoted (the repair).

    ``joined_at`` is when the member joined Main: a Main row edited after it is
    newer than anything the merge would have landed, so it keeps its key where
    ``main_edit_wins``. ``on_replaced`` gets the full rows of Main rows the
    branch's replace, before they are deleted; ``on_kept`` the ``(branch id,
    Main id)`` pairs a Main row keeps.
    """

    joined_at: datetime
    on_replaced: Callable[[str, list[Any]], None] | None = None
    on_kept: Callable[[str, list[tuple[uuid.UUID, uuid.UUID]]], None] | None = None


def plan_kind(
    session: Session,
    *,
    table: str,
    spec: AnnotationTable,
    kind: str | None,
    branch_id: uuid.UUID,
    residual_id: uuid.UUID | None,
    on_commit_drop: bool = True,
) -> bool:
    """Stage ``_PLAN`` (id, target, rank) for one table and kind; False if nothing can promote.

    The flip plans and applies in one transaction; the repair keeps the plan
    (``on_commit_drop=False``) and applies it in committed windows.
    """

    owner_table = spec.parent_table or (asset_table(kind) if kind else None)
    column = f"annotation.{spec.id_column}"
    remap_join, target = "", column
    if owner_table is None:
        # A row naming no parent at all: a project-wide default.
        if not spec.null_parent or kind is not None:
            return False
        parent = f"{column} IS NULL"
    else:
        labelled = "project_branch_id" in SQLModel.metadata.tables[owner_table].c
        if labelled and spec.remap and kind is not None:
            remap = create_remap(
                session, kind, [branch_id, residual_id], on_commit_drop=on_commit_drop
            )
            remap_join = f"LEFT JOIN {remap} remap ON remap.working_id = {column} "
            target = f"COALESCE(remap.logical_id, {column})"
        visible = main_owned_sql("asset", table=owner_table) if labelled else "TRUE"
        parent = (
            f"EXISTS (SELECT 1 FROM {owner_table} asset WHERE asset.id = {target} AND {visible})"
        )
    key = natural_key(table, spec.id_column)
    partition = ", ".join(
        target if name == spec.id_column else f"annotation.{name}" for name in key
    )
    rank = (
        f"row_number() OVER (PARTITION BY {partition} "
        "ORDER BY annotation.updated_at DESC, annotation.id)"
        if key
        else "1"
    )
    kind_filter = ""
    if spec.kind_column:
        kind_filter = (
            f"AND annotation.{spec.kind_column} = :kind "
            if kind is not None
            else f"AND annotation.{spec.kind_column} IS NULL "
        )
    where = f"AND {spec.where} " if spec.where else ""
    session.execute(text(f"DROP TABLE IF EXISTS {_PLAN}"))
    session.execute(
        text(
            f"CREATE TEMP TABLE {_PLAN} {'ON COMMIT DROP ' if on_commit_drop else ''}AS "
            f"SELECT annotation.id, {target} AS target, {rank} AS rank FROM {table} annotation "
            f"{remap_join}WHERE annotation.project_branch_id = :branch {kind_filter}{where}"
            f"AND {parent}"
        ),
        {"branch": branch_id, "kind": kind},
    )
    if not on_commit_drop:
        session.execute(text(f"CREATE INDEX ON {_PLAN} (id) WHERE rank = 1"))
        session.execute(text(f"ANALYZE {_PLAN}"))
    return True


def apply_plan(
    session: Session,
    *,
    table: str,
    spec: AnnotationTable,
    window: tuple[uuid.UUID | None, uuid.UUID] | None = None,
    retroactive: Retroactive | None = None,
) -> dict[str, int]:
    """Promote the planned rows (those in ``(after, upto]`` of ``window``).

    ``{table}`` counts promoted rows, ``{table}.replaced`` Main rows the
    branch's replaced, ``{table}.main_kept`` branch rows left behind because
    a Main row keeps their key.
    """

    params: dict[str, Any] = {}
    batch = "plan.rank = 1"
    if window is not None:
        batch += " AND (CAST(:after AS uuid) IS NULL OR plan.id > :after) AND plan.id <= :upto"
        params.update(after=window[0], upto=window[1])
    key = natural_key(table, spec.id_column)
    counts: dict[str, int] = {}
    twin = " AND ".join(
        (
            f"(main.{name} = plan.target OR (main.{name} IS NULL AND plan.target IS NULL))"
            if spec.null_parent
            else f"main.{name} = plan.target"
        )
        if name == spec.id_column
        else f"main.{name} IS NOT DISTINCT FROM annotation.{name}"
        for name in key
    )
    twin = f"{twin} AND {main_owned_sql('main')}"
    pairs = f"FROM {_PLAN} plan JOIN {table} annotation ON annotation.id = plan.id, {table} main"
    if key and spec.policy == "branch":
        replaced = f"{batch} AND {twin} AND ({spec.replace_where})"
        if retroactive is not None and spec.main_edit_wins:
            replaced += " AND main.updated_at <= :joined_at"
            params["joined_at"] = retroactive.joined_at
        if retroactive is not None and retroactive.on_replaced is not None:
            rows = session.execute(
                text(f"SELECT to_jsonb(main) AS row {pairs} WHERE {replaced}"), params
            ).scalars()
            retroactive.on_replaced(table, list(rows))
        for referrer, reference in spec.referenced_by:
            session.execute(
                text(
                    f"UPDATE {referrer} ref SET {reference} = plan.id {pairs} "
                    f"WHERE {replaced} AND ref.{reference} = main.id"
                ),
                params,
            )
        counts[f"{table}.replaced"] = rowcount(
            session.execute(
                text(
                    f"DELETE FROM {table} main USING {_PLAN} plan JOIN {table} annotation "
                    f"ON annotation.id = plan.id WHERE {replaced}"
                ),
                params,
            )
        )
    # A Main row still holding the key (policy ``main``, or one the branch's
    # does not replace) keeps it; the branch's stays behind.
    keep_main = ""
    if key:
        keep_main = f"AND NOT EXISTS (SELECT 1 FROM {table} main WHERE {twin})"
        if retroactive is not None and retroactive.on_kept is not None:
            kept = session.execute(
                text(f"SELECT plan.id, main.id {pairs} WHERE {batch} AND {twin}"), params
            ).all()
            counts[f"{table}.main_kept"] = len(kept)
            if kept:
                retroactive.on_kept(table, [(branch, main) for branch, main in kept])
        else:
            counts[f"{table}.main_kept"] = int(
                session.execute(
                    text(f"SELECT count(*) {pairs} WHERE {batch} AND {twin}"), params
                ).scalar_one()
            )
    counts[table] = rowcount(
        session.execute(
            text(
                f"UPDATE {table} annotation SET project_branch_id = NULL, "
                f"{spec.id_column} = plan.target FROM {_PLAN} plan "
                f"WHERE annotation.id = plan.id AND {batch} {keep_main}"
            ),
            params,
        )
    )
    return counts


def plan_windows(session: Session, size: int) -> list[tuple[uuid.UUID | None, uuid.UUID]]:
    """``(after, upto]`` id windows of at most ``size`` planned rows that can promote."""

    bounds = session.execute(
        text(
            f"SELECT id FROM (SELECT id, row_number() OVER (ORDER BY id) AS n FROM {_PLAN} "
            "WHERE rank = 1) numbered WHERE n % :size = 0 OR n = (SELECT count(*) FROM "
            f"{_PLAN} WHERE rank = 1) ORDER BY id"
        ),
        {"size": size},
    ).scalars()
    windows: list[tuple[uuid.UUID | None, uuid.UUID]] = []
    after: uuid.UUID | None = None
    for upto in bounds:
        windows.append((after, upto))
        after = upto
    return windows


def planned_duplicates(session: Session) -> int:
    """Planned rows another row of the branch with the same key outranks (never promoted)."""

    return int(session.execute(text(f"SELECT count(*) FROM {_PLAN} WHERE rank > 1")).scalar_one())


def annotation_kinds(session: Session, table: str, branch_id: uuid.UUID) -> list[str | None]:
    """The asset kinds ``table``'s branch rows name (a single-kind table's own)."""

    spec = ANNOTATION_TABLES[table]
    if spec.kind_column is None:
        return [spec.kind]
    kinds = session.execute(
        text(f"SELECT DISTINCT {spec.kind_column} FROM {table} WHERE project_branch_id = :branch"),
        {"branch": branch_id},
    ).scalars()
    return [
        kind
        for kind in kinds
        if not (kind is None and spec.parent_table is None and not spec.null_parent)
    ]


def promote_annotations(
    session: Session,
    branch_id: uuid.UUID,
    residual_id: uuid.UUID | None,
    done: StatementDone,
) -> dict[str, int]:
    """Promote every annotation table's branch rows on Main-visible assets."""

    counts: dict[str, int] = {}
    for table, spec in ANNOTATION_TABLES.items():
        for kind in annotation_kinds(session, table, branch_id):
            planned = plan_kind(
                session,
                table=table,
                spec=spec,
                kind=kind,
                branch_id=branch_id,
                residual_id=residual_id,
            )
            promoted = apply_plan(session, table=table, spec=spec) if planned else {}
            for name, value in promoted.items():
                counts[name] = counts.get(name, 0) + value
        done(f"flip.annotations.{table}", counts.get(table, 0))
    counts.update(promote_engagements(session, branch_id, done))
    return counts


def promote_engagements(
    session: Session, branch_id: uuid.UUID, done: StatementDone
) -> dict[str, int]:
    """The branch's engagement plans move to Main; the merge clears their merge gate."""

    params = {"branch": branch_id}
    closed = rowcount(
        session.execute(
            text(
                "UPDATE agent_engagements engagement SET status = 'abandoned' "
                "WHERE engagement.project_branch_id = :branch AND engagement.status = 'active' "
                "AND EXISTS (SELECT 1 FROM agent_engagements main WHERE main.project_id = "
                "engagement.project_id AND main.status = 'active' "
                f"AND {main_owned_sql('main')})"
            ),
            params,
        )
    )
    promoted = rowcount(
        session.execute(
            text(
                "UPDATE agent_engagements SET project_branch_id = NULL, gates = COALESCE(("
                "SELECT jsonb_agg(CASE WHEN gate ->> 'gate_kind' = 'branch_merge' AND "
                "gate ->> 'status' = 'open' THEN gate || jsonb_build_object('status', "
                "'cleared', 'cleared_at', to_char(now() AT TIME ZONE 'UTC', "
                "'YYYY-MM-DD\"T\"HH24:MI:SS\"Z\"'), 'cleared_by', 'branch_merge') ELSE gate END "
                "ORDER BY ordinal) FROM jsonb_array_elements(gates) WITH ORDINALITY "
                "AS gates_(gate, ordinal)), '[]'::jsonb) WHERE project_branch_id = :branch"
            ),
            params,
        )
    )
    done("flip.annotations.agent_engagements", promoted)
    return {"agent_engagements": promoted, "agent_engagements.closed": closed}


__all__ = [
    "ANNOTATION_TABLES",
    "AnnotationTable",
    "Retroactive",
    "annotation_kinds",
    "apply_plan",
    "natural_key",
    "plan_kind",
    "plan_windows",
    "planned_duplicates",
    "promote_annotations",
    "promote_engagements",
]
