"""Main's rows as disjoint per-owner arms, for reads that must stay on indexes.

``branch_visibility.main_owned_sql`` is one ``OR`` over the owners of Main's
rows (the unlabelled base and each merged member). PostgreSQL cannot seek or
order a partial or label-keyed index under that ``OR``, and it cannot see the
member list at plan time, so a Main read under it walks every branch's rows the
other conditions select. These builders split the same ownership rule into one
arm per owner, each index-seekable, for ``UNION ALL`` rewrites; the rule itself
stays in ``branch_visibility``.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import Select, and_, any_, literal, select, true, union_all
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.sql.elements import ColumnElement
from sqlmodel import col

from backend.core.ontology.branch_visibility import (
    BRANCH_COLUMN,
    MAIN_MEMBER_BRANCHES_SQL,
    _in_place,
    _orm_column,
    _orm_table,
    main_member_branches,
    main_owned_clause,
    main_owned_sql,
)

#: True while any branch is a member. It references no outer row, so PostgreSQL
#: runs it once as a one-time filter over the member arm: with no members the
#: arm reads nothing, whatever plan the arm got.
ANY_MAIN_MEMBER_SQL = f"EXISTS ({MAIN_MEMBER_BRANCHES_SQL})"


def main_arms_sql(
    alias: str | None,
    *,
    table: str | None = None,
    column: str = BRANCH_COLUMN,
) -> list[str]:
    """``main_owned_sql`` split into disjoint arms for ``UNION ALL`` rewrites.

    PostgreSQL cannot order a page or count from one partial index under the
    OR in ``main_owned_sql``. Each arm here has its own index: the base arm
    (``IS NULL``) and, for layered tables, the member arm. The member
    arm is an ``IN`` semi-join so the planner sizes it from the member list
    instead of guessing an unknown array; it must stand in a top-level AND.
    It is gated by ``ANY_MAIN_MEMBER_SQL``: with no members the planner still
    plans the arm, and a plan that scans the table for it (all branches' rows)
    would otherwise run.
    A table without a member arm gets ``[main_owned_sql(...)]``, unchanged.

    An ordered page needs one index scan per member: ``main_owned_key_page``.
    """

    if not _in_place(table):
        return [main_owned_sql(alias, table=table, column=column)]
    label = f"{alias}.{column}" if alias else column
    return [
        f"{label} IS NULL",
        f"{ANY_MAIN_MEMBER_SQL} AND {label} IN ({MAIN_MEMBER_BRANCHES_SQL})",
    ]


def visible_rows_sql(table: str, *, branch: str, where: str | None = None) -> str:
    """``table``'s rows visible from SQL expression ``branch`` (NULL on Main).

    One ``UNION ALL`` arm per owner: ``main_arms_sql`` (base, and the gated
    member arm) and the branch's own rows (none on Main). PostgreSQL pushes the
    caller's conditions into every arm, so each arm reads its own index range
    or partial index, where one ``OR`` over the owners reads every branch's
    rows the other conditions select and filters them out. Alias it like the
    table.
    """

    arms = [*main_arms_sql(None, table=table), f"{BRANCH_COLUMN} = {branch}"]
    scoped = (f" AND ({where})") if where else ""
    selects = (f"SELECT * FROM {table} WHERE {arm}{scoped}" for arm in arms)
    return "(" + " UNION ALL ".join(selects) + ")"


def main_arm_clauses(target: Any) -> list[ColumnElement[bool]]:
    """ORM twin of ``main_arms_sql``: one clause per arm of ``main_owned_clause``."""

    column = col(_orm_column(target))
    table = _orm_table(target)
    if not _in_place(table):
        return [main_owned_clause(target)]
    members = main_member_branches()
    return [column.is_(None), and_(members.exists(), column.in_(members))]


def main_arm_clauses_resolved(session: Any, target: Any) -> list[ColumnElement[bool]]:
    """``main_arm_clauses`` with the member branches read now, as a literal array.

    For an arm correlated to an outer row, such as a recursive step's
    ``LATERAL``: under the ``IN`` semi-join PostgreSQL reads every row the
    correlation selects and then probes membership, once per outer row. A
    literal array is one index condition. With no members there is no
    member arm.
    """

    column = col(_orm_column(target))
    if not _in_place(_orm_table(target)):
        return [main_owned_clause(target)]
    members = list(session.scalars(main_member_branches()))
    if not members:
        return [column.is_(None)]
    member_ids = literal(members, ARRAY(PG_UUID(as_uuid=True)))
    return [column.is_(None), column == any_(member_ids)]


def main_owned_key_page(
    target: Any, key: Any, conditions: list[ColumnElement[bool]], limit: int
) -> Select[Any]:
    """The first ``limit`` values of ``key`` over Main's rows of ``target`` matching ``conditions``.

    One ordered index scan per owner: the base arm (``IS NULL``) and, for a
    layered table, one per merged member, joined LATERAL so each reads its own
    label's range in ``key`` order. Under the Main ``OR`` no index delivers
    ``key`` order for both labels, so every page sorted or walked all of
    Main's matching rows. Select it with ``include_all_project_branches``:
    the arms already say which rows are Main's.
    """

    column = col(_orm_column(target))
    key = col(key)
    base = select(key.label("key")).where(*conditions, column.is_(None))
    if not _in_place(_orm_table(target)):
        return base.order_by(key).limit(limit)
    members = main_member_branches().subquery("page_member")
    member_page = (
        select(key.label("key"))
        .where(*conditions, column == members.c.branch_id)
        .order_by(key)
        .limit(limit)
        .lateral("member_page")
    )
    arms = union_all(
        base.order_by(key).limit(limit),
        select(member_page.c.key).select_from(members.join(member_page, true())),
    ).subquery("main_page")
    return select(arms.c.key).order_by(arms.c.key).limit(limit)


__all__ = [
    "ANY_MAIN_MEMBER_SQL",
    "main_arm_clauses",
    "main_arms_sql",
    "main_owned_key_page",
    "visible_rows_sql",
]
