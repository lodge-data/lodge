"""The one place that decides which rows belong to Main or to a branch.

Every read, join and ownership check on ``project_branch_id`` goes through these
functions instead of spelling ``project_branch_id IS NULL`` by hand; the
contract test ``tests/contracts/access/test_branch_visibility_contract.py``
keeps new code from spelling it again.

Main owns the unlabelled rows. For the layered tables (``LAYERED_TABLES``) it
also owns the rows of branches recorded in ``project_main_members``: a merge
joins a branch to Main with one row instead of relabelling its rows, and
compaction relabels them later (docs/architecture/project-branch-layered-main.md). Every
member is Main in every layered table. SQL reads the member list inside the
statement, so one statement never sees two membership states; with no members
the extra arm matches nothing.

A layered table's namespace column (``branch_scope_id``) holds
``coalesce(project_branch_id, MAIN_NAMESPACE_ID)``; a member row keeps its
branch there too, so scope it with the ``*namespace*`` builders, never
``= <zero uuid>``.

Raw-SQL builders take the table alias (or any SQL expression) and return a
fragment; ORM builders take a mapped class, alias or column. Pass ``table`` so
the layered tables get their membership arm.
"""

from __future__ import annotations

import time
import uuid
from typing import Any

from sqlalchemy import (
    Select,
    and_,
    event,
    func,
    inspect,
    literal,
    literal_column,
    or_,
    select,
    text,
)
from sqlalchemy.dialects.postgresql import array as pg_array
from sqlalchemy.orm import Session as OrmSession
from sqlalchemy.orm import object_session
from sqlalchemy.orm.exc import UnmappedInstanceError
from sqlalchemy.sql.elements import ColumnElement
from sqlmodel import col

from backend.core.project_branches.contract_tables import LAYERED_TABLES, MAIN_NAMESPACE_ID
from backend.core.security.sql_safety import validate_identifier

BRANCH_COLUMN = "project_branch_id"
MAIN_MEMBER_BRANCHES_SQL = (
    "SELECT main_member.branch_id FROM project_main_members main_member "
    "WHERE main_member.state = 'member'"
)
MAIN_MEMBERS_SQL = f"ARRAY({MAIN_MEMBER_BRANCHES_SQL})"
#: Every namespace-column value whose rows Main owns: the zero UUID and each member.
MAIN_NAMESPACE_IDS_SQL = f"(ARRAY['{MAIN_NAMESPACE_ID}'::uuid] || {MAIN_MEMBERS_SQL})"
_MEMBERS_CACHE_KEY = "lodge_main_member_ids"
_MEMBERS_WRITTEN_KEY = "lodge_main_members_written"
_PROCESS_MEMBERS_TTL_SECONDS = 5.0
_process_members: tuple[float, frozenset[uuid.UUID]] | None = None


def _column(alias: str | None, column: str) -> str:
    return f"{alias}.{column}" if alias else column


def _in_place(table: str | None) -> bool:
    """Whether Main rows of ``table`` include member branches' rows."""

    return table in LAYERED_TABLES


def _member_sql(expression: str) -> str:
    """SQL true when ``expression`` (a label or namespace value) is a member branch.

    ``= ANY`` is the index condition. PostgreSQL cannot see the member list,
    so it sizes ``= ANY`` of it as ten average values, which is nearly every
    labelled row: Main then looks like every branch's rows and loses its
    indexes and join orders. The containment test is always true alongside
    ``= ANY``; its default selectivity (half a percent) sizes the member rows
    as a small share, which is what they are with zero members and what a
    Main read of one entity sees with one.
    """

    return f"({expression} = ANY({MAIN_MEMBERS_SQL}) AND ARRAY[{expression}] <@ {MAIN_MEMBERS_SQL})"


def main_owned_sql(
    alias: str | None,
    *,
    table: str | None = None,
    column: str = BRANCH_COLUMN,
) -> str:
    """SQL that is true for rows Main owns."""

    label = _column(alias, column)
    if _in_place(table):
        return f"({label} IS NULL OR {_member_sql(label)})"
    return f"{label} IS NULL"


def main_namespace_ids_sql() -> str:
    """SQL array of Main's namespace values; ``col = ANY(...)`` stays an index condition."""

    return MAIN_NAMESPACE_IDS_SQL


def owned_namespace_ids_sql(owner: uuid.UUID | None, *, param: str) -> str:
    """SQL array of the namespace values ``owner`` owns (``None``: Main; else ``:param``)."""

    if owner is None:
        return MAIN_NAMESPACE_IDS_SQL
    return f"ARRAY[CAST(:{param} AS uuid)]"


def visible_namespace_ids_sql(branch: str) -> str:
    """SQL array of the namespace values visible from ``branch`` (NULL on Main)."""

    return f"({MAIN_NAMESPACE_IDS_SQL} || ARRAY[CAST({branch} AS uuid)])"


def namespace_owned_clause(column: Any, owner: uuid.UUID | None) -> ColumnElement[bool]:
    """ORM clause for rows whose namespace ``column`` ``owner`` owns; ``None`` means Main."""

    if owner is None:
        return col(column) == func.any(literal_column(MAIN_NAMESPACE_IDS_SQL))
    return col(column) == owner


def main_member_branches() -> Select[Any]:
    """The member branches, as a selectable; their rows of a layered table are Main."""

    from backend.models.project_main_members import ProjectMainMember

    # A literal, not a bind, so the planner can prove the partial index
    # ``ix_project_main_members_active`` at plan time.
    return select(col(ProjectMainMember.branch_id)).where(
        col(ProjectMainMember.state) == literal_column("'member'")
    )


def has_member_arm(table_name: str | None) -> bool:
    """Whether Main rows of ``table_name`` can include merged branches' rows."""

    return _in_place(table_name)


def branch_owned_sql(
    alias: str | None,
    *,
    param: str = "project_branch_id",
    table: str | None = None,
    column: str = BRANCH_COLUMN,
    owner_alias: str | None = None,
    owner_column: str = "branch_id",
) -> str:
    """SQL for one branch owner, from a bind or a validated joined column."""

    del table
    if owner_alias is not None:
        owner = f"{validate_identifier(owner_alias)}.{validate_identifier(owner_column)}"
        return f"{_column(alias, column)} = {owner}"
    return f"{_column(alias, column)} = :{param}"


def not_main_owned_sql(
    alias: str | None,
    *,
    table: str | None = None,
    column: str = BRANCH_COLUMN,
) -> str:
    """SQL that is true for rows some branch (not Main) owns."""

    label = _column(alias, column)
    if _in_place(table):
        return f"({label} IS NOT NULL AND {label} <> ALL({MAIN_MEMBERS_SQL}))"
    return f"{label} IS NOT NULL"


def same_scope_sql(
    left: str,
    right: str,
    *,
    left_table: str | None = None,
    right_table: str | None = None,
) -> str:
    """SQL that is true when two branch labels name the same owner.

    ``left`` and ``right`` are complete label expressions, for example
    ``"entity.project_branch_id"``. Two Main rows compare equal whatever label
    each carries, so a member row still joins its Main neighbours.
    """

    exact = f"{left} IS NOT DISTINCT FROM {right}"
    if not (_in_place(left_table) or _in_place(right_table)):
        return exact
    return (
        f"({exact} OR ({main_owned_sql(None, table=left_table, column=left)}"
        f" AND {main_owned_sql(None, table=right_table, column=right)}))"
    )


def scope_owned_sql(
    alias: str | None,
    *,
    param: str = "project_branch_id",
    table: str | None = None,
    column: str = BRANCH_COLUMN,
) -> str:
    """Rows owned by the current scope: Main's rows on Main, else the branch's."""

    from backend.core.ontology.branch_scope import current_project_branch_id

    if current_project_branch_id() is None:
        return main_owned_sql(alias, table=table, column=column)
    return branch_owned_sql(alias, param=param, table=table, column=column)


def main_owned_clause(target: Any) -> ColumnElement[bool]:
    """ORM clause for rows Main owns. ``target`` is a model, alias or its column."""

    column = col(_orm_column(target))
    table = _orm_table(target)
    if not _in_place(table):
        return column.is_(None)
    # The member test of ``_member_sql``: ``= ANY`` to seek, containment to size.
    members: ColumnElement[Any] = literal_column(MAIN_MEMBERS_SQL)
    return or_(
        column.is_(None),
        and_(column == func.any(members), pg_array([column]).contained_by(members)),
    )


def main_owned_dml_clause(target: Any, session: OrmSession) -> ColumnElement[bool]:
    """``main_owned_clause`` for bulk UPDATE/DELETE, spelled so the ORM can evaluate it.

    SQLAlchemy synchronizes the session after a bulk statement by evaluating
    its WHERE clause in Python; a subquery defeats that and makes it fetch every
    matching id first. The member list is read once per transaction instead:
    with no members the clause is the plain ``IS NULL`` it always was.
    """

    column = col(_orm_column(target))
    table = _orm_table(target)
    members = main_member_ids(session) if _in_place(table) else frozenset()
    if not members:
        return column.is_(None)
    return or_(column.is_(None), column.in_(sorted(members)))


def not_main_owned_clause(target: Any) -> ColumnElement[bool]:
    column = col(_orm_column(target))
    table = _orm_table(target)
    if not _in_place(table):
        return column.is_not(None)
    return and_(column.is_not(None), column != func.all(literal_column(MAIN_MEMBERS_SQL)))


def owned_by_clause(target: Any, owner: uuid.UUID | None) -> ColumnElement[bool]:
    """ORM clause for rows owned by ``owner``; ``None`` means Main.

    Use this instead of ``col(Model.project_branch_id) == scope``: that
    comparison compiles to ``IS NULL`` for Main only by accident of SQLAlchemy's
    ``None`` handling, which hides it from review.
    """

    if owner is None:
        return main_owned_clause(target)
    return col(_orm_column(target)) == owner


def owned_by_dml_clause(
    target: Any, owner: uuid.UUID | None, session: OrmSession
) -> ColumnElement[bool]:
    """``owned_by_clause`` for bulk UPDATE/DELETE (see ``main_owned_dml_clause``)."""

    if owner is None:
        return main_owned_dml_clause(target, session)
    return col(_orm_column(target)) == owner


def owned_by_label_clause(target: Any, label: uuid.UUID | None) -> ColumnElement[bool]:
    """Rows owned by whoever owns ``label``, a label read off a layered row.

    A merged branch's label names Main, so its rows match Main's. Decided in
    SQL, so no session is needed to read the member list.
    """

    if label is None:
        return main_owned_clause(target)
    column = col(_orm_column(target))
    return or_(
        column == label,
        and_(main_owned_clause(target), literal(label).in_(main_member_branches())),
    )


def same_owner_clause(left: Any, right: Any) -> ColumnElement[bool]:
    """ORM twin of ``same_scope_sql``: two labels that name the same owner.

    ``left`` and ``right`` are mapped columns (or models). Two Main rows match
    whatever label each carries, so a fact a merged branch wrote on a Main
    entity still joins that entity.
    """

    left_column = col(_orm_column(left))
    right_column = col(_orm_column(right))
    exact = left_column.is_not_distinct_from(right_column)
    if not (_in_place(_orm_table(left)) or _in_place(_orm_table(right))):
        return exact
    return or_(exact, and_(main_owned_clause(left), main_owned_clause(right)))


def main_member_ids(session: OrmSession) -> frozenset[uuid.UUID]:
    """Member branches as of this transaction; their rows of a layered table are Main.

    A member takes no more writes anywhere. Cached per transaction because
    guards ask per row. A flush that writes a member row
    (the merge flip) clears the cache, so the flip's own later checks already
    see the new member.
    """

    transaction = session.get_transaction()
    cached = session.info.get(_MEMBERS_CACHE_KEY)
    if cached is None or cached[0] is not transaction:
        members = frozenset(session.execute(text(MAIN_MEMBER_BRANCHES_SQL)).scalars().all())
        cached = (transaction, members)
        session.info[_MEMBERS_CACHE_KEY] = cached
    return cached[1]


@event.listens_for(OrmSession, "after_flush")
def _forget_members_after_membership_write(session: OrmSession, _context: Any) -> None:
    global _process_members
    if any(
        getattr(row, "__tablename__", None) == "project_main_members"
        for row in (*session.new, *session.dirty, *session.deleted)
    ):
        session.info.pop(_MEMBERS_CACHE_KEY, None)
        # This process's short-lived copy too, now and once the write commits:
        # a reader in the process that merged must not hide the new member's
        # rows for the cache's lifetime.
        _process_members = None
        session.info[_MEMBERS_WRITTEN_KEY] = True


@event.listens_for(OrmSession, "after_commit")
def _forget_process_members_after_commit(session: OrmSession) -> None:
    global _process_members
    if session.info.pop(_MEMBERS_WRITTEN_KEY, False):
        _process_members = None


def is_main_owned(row: Any, session: OrmSession | None = None) -> bool:
    """Python twin of ``main_owned_sql`` for a loaded row."""

    label = getattr(row, BRANCH_COLUMN, None)
    if label is None:
        return True
    table = getattr(row, "__tablename__", None)
    if not _in_place(table):
        return False
    if session is None:
        try:
            session = object_session(row)
        except UnmappedInstanceError:
            # Built outside the ORM (raw rows, copies): no session to ask.
            session = None
    return is_main_label(label, table=table, session=session)


def is_main_label(
    label: uuid.UUID | None, *, table: str | None, session: OrmSession | None = None
) -> bool:
    """``is_main_owned`` for a bare label read from ``table`` (result tuples, dicts)."""

    if label is None:
        return True
    if not _in_place(table):
        return False
    if session is not None:
        return label in main_member_ids(session)
    # A detached or unmapped row still needs the answer: hiding a member's
    # rows here made merged Main data vanish from readers (time series).
    return label in _process_member_ids()


def owner_of(row: Any, session: OrmSession | None = None) -> uuid.UUID | None:
    """The row's owner: ``None`` for Main (member labels included), else its branch.

    Compare owners, never raw labels: a merged branch's rows keep its label but
    belong to Main, so ``a.project_branch_id != b.project_branch_id`` calls two
    Main rows foreign.
    """

    return None if is_main_owned(row, session) else getattr(row, BRANCH_COLUMN)


def owner_of_label(
    label: uuid.UUID | None, *, table: str, session: OrmSession | None = None
) -> uuid.UUID | None:
    """``owner_of`` for a bare label read from ``table``."""

    return None if is_main_label(label, table=table, session=session) else label


def _process_member_ids() -> frozenset[uuid.UUID]:
    """Member branches read in a short session of its own, cached briefly.

    Membership changes only when a merge flips or compaction finishes, so a
    few seconds of staleness only delays those, never shows a non-member.
    """

    global _process_members
    now = time.monotonic()
    cached = _process_members
    if cached is not None and now - cached[0] < _PROCESS_MEMBERS_TTL_SECONDS:
        return cached[1]
    from backend.core.db.session import get_session

    with get_session() as session:
        members = frozenset(session.execute(text(MAIN_MEMBER_BRANCHES_SQL)).scalars().all())
    _process_members = (now, members)
    return members


def is_owned_by(row: Any, owner: uuid.UUID | None, session: OrmSession | None = None) -> bool:
    """Whether ``owner`` owns the row; ``None`` means Main."""

    if owner is None:
        return is_main_owned(row, session)
    return getattr(row, BRANCH_COLUMN, None) == owner


def _orm_column(target: Any) -> Any:
    column = getattr(target, BRANCH_COLUMN, None)
    return target if column is None else column


def _orm_table(target: Any) -> str | None:
    """The table name behind a model, an aliased model, or a column."""

    name = getattr(target, "__tablename__", None)
    if isinstance(name, str):
        return name
    column_table = getattr(getattr(target, "table", None), "name", None)
    if isinstance(column_table, str):
        return column_table
    info = inspect(target, raiseerr=False)
    mapper = getattr(info, "mapper", None)
    local = getattr(mapper, "local_table", None)
    return getattr(local, "name", None)


__all__ = [
    "BRANCH_COLUMN",
    "MAIN_MEMBER_BRANCHES_SQL",
    "MAIN_MEMBERS_SQL",
    "MAIN_NAMESPACE_IDS_SQL",
    "branch_owned_sql",
    "is_main_label",
    "is_main_owned",
    "is_owned_by",
    "has_member_arm",
    "main_member_branches",
    "main_member_ids",
    "main_namespace_ids_sql",
    "main_owned_clause",
    "main_owned_dml_clause",
    "main_owned_sql",
    "namespace_owned_clause",
    "not_main_owned_clause",
    "not_main_owned_sql",
    "owned_by_clause",
    "owned_by_dml_clause",
    "owned_by_label_clause",
    "owned_namespace_ids_sql",
    "owner_of",
    "owner_of_label",
    "same_owner_clause",
    "same_scope_sql",
    "scope_owned_sql",
    "visible_namespace_ids_sql",
]
