"""Frozen DDL for the Main member adoption triggers.

A member branch's rows in a membership-visible table count as Main while they
keep the member's label. Their unique keys include the label, so a Main insert
with the same natural key would create a second, NULL-labelled Main row beside
the member's (invariant I2 of docs/architecture/project-branch-layered-main.md). Each
covered table gets a ``BEFORE INSERT`` trigger that, for a Main insert whose
key a member row already holds, gives the new row that member's label. The
insert then conflicts with the member row: ``ON CONFLICT`` upserts update it
in place (it stays Main) and a plain insert fails exactly as a duplicate Main
insert always has. Updating the member row from the trigger is not possible:
Postgres refuses to let ``ON CONFLICT`` touch a row the same command already
modified.

The trigger fires only for Main inserts (``WHEN project_branch_id IS NULL``).
Versions 1 and 2 check that any member exists (``project_main_members`` is
empty until a membership merge runs), then do one lookup per key with the
label matched by ``= ANY(members)``. Version 3 reads the member branches once
and, per key, probes each member with every key column matched by ``=`` (or
``IS NULL`` for a nullable column of a ``NULLS NOT DISTINCT`` key in the
branch where the new value is NULL), so each probe is a unique-index lookup.

Append-only (see ``generated_triggers``): migrations call :func:`families`
with their own snapshot of the keys.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable
from itertools import product
from typing import NamedTuple

from backend.migrations.generated_triggers import TableTriggers, group_by_table, identifier

FUNCTION_PREFIX = "lodge_main_adopt_"
TRIGGER_PREFIX = f"trg_{FUNCTION_PREFIX}"
_LABEL = "project_branch_id"
_MEMBERS = "ARRAY(SELECT branch_id FROM project_main_members WHERE state = 'member')"


class AdoptionKey(NamedTuple):
    """One unique key that includes the branch label."""

    table: str
    #: The unique index or constraint the key comes from.
    name: str
    #: ``project_branch_id``, or the table's namespace column (``branch_scope_id``).
    label: str
    #: Key columns besides the label, in index order.
    columns: tuple[str, ...]
    #: Columns that must be non-NULL for the key to apply (partial index
    #: ``col IS NOT NULL``, or a nullable column of a NULLS DISTINCT key).
    present: tuple[str, ...] = ()
    #: Nullable key columns whose NULLs are equal (NULLS NOT DISTINCT).
    nullable: tuple[str, ...] = ()


def _lookup(key: AdoptionKey, nulls: frozenset[str], label_match: str) -> str:
    matches = [
        f"target.{column} IS NULL" if column in nulls else f"target.{column} = NEW.{column}"
        for column in key.columns
    ]
    # INTO NEW.project_branch_id: a miss sets it to NULL, which it already is.
    return (
        f"SELECT target.{key.label} INTO NEW.{_LABEL} FROM {key.table} AS target\n"
        f" WHERE {' AND '.join(matches)}\n"
        f"   AND target.{key.label} {label_match}\n"
        " LIMIT 1;"
    )


def _probe(key: AdoptionKey, label_match: str) -> str:
    """Look the new row's key up among labelled rows; adopt the label on a hit."""

    variants = [
        frozenset(column for column, null in zip(key.nullable, combo) if null)
        for combo in product((False, True), repeat=len(key.nullable))
    ]
    if len(variants) == 1:
        lookup = _lookup(key, variants[0], label_match)
    else:
        branches = []
        for position, nulls in enumerate(variants):
            if position == len(variants) - 1:
                branches.append(f"ELSE\n{_lookup(key, nulls, label_match)}")
                continue
            condition = " AND ".join(
                f"NEW.{column} IS {'' if column in nulls else 'NOT '}NULL"
                for column in key.nullable
            )
            keyword = "IF" if position == 0 else "ELSIF"
            branches.append(f"{keyword} {condition} THEN\n{_lookup(key, nulls, label_match)}")
        lookup = "\n".join(branches) + "\nEND IF;"
    namespace = f"NEW.{key.label} := NEW.{_LABEL};\n" if key.label != _LABEL else ""
    return f"{lookup}\nIF FOUND THEN\n{namespace}RETURN NEW;\nEND IF;"


def _when_present(key: AdoptionKey, body: str) -> str:
    """Run ``body`` only when the key's required columns are set on the new row."""

    if not key.present:
        return body
    guard = " AND ".join(f"NEW.{column} IS NOT NULL" for column in key.present)
    return f"IF {guard} THEN\n{body}\nEND IF;"


def _adopt(key: AdoptionKey, members: str = _MEMBERS) -> str:
    return _when_present(key, _probe(key, f"= ANY({members})"))


def families(keys: Iterable[AdoptionKey]) -> list[TableTriggers]:
    """The trigger for every table in ``keys`` (version 1 of this family)."""

    result = []
    for table, table_keys in group_by_table(keys).items():
        function = identifier(f"{FUNCTION_PREFIX}{table}")
        body = (
            "IF EXISTS (SELECT 1 FROM project_main_members WHERE state = 'member') THEN\n"
            + "\n".join(_adopt(key) for key in table_keys)
            + "\nEND IF;\nRETURN NEW;"
        )
        result.append(
            TableTriggers(
                table=table,
                functions=((function, body),),
                triggers=(
                    (
                        identifier(f"trg_{function}"),
                        f"BEFORE INSERT ON {table} FOR EACH ROW "
                        f"WHEN (NEW.{_LABEL} IS NULL) EXECUTE FUNCTION {function}()",
                    ),
                ),
            )
        )
    return result


_LAYERED_MEMBERS = (
    "ARRAY(SELECT main_member.branch_id FROM project_main_members main_member "
    "WHERE main_member.state = 'member' AND EXISTS (SELECT 1 FROM project_main_member_layers "
    "layer WHERE layer.branch_id = main_member.branch_id))"
)


def families_v2(
    keys: Iterable[AdoptionKey], membership_tables: Collection[str]
) -> list[TableTriggers]:
    """Version 2: a table outside ``membership_tables`` adopts only layered members' rows.

    A membership merge's member is Main only in the membership tables; its
    other labelled rows are not Main's, so a Main insert must not land in
    them. A layered merge's member is Main in every layered table. For the
    membership tables the SQL is exactly version 1's.
    """

    grouped = group_by_table(keys)
    result = []
    for family in families([key for table_keys in grouped.values() for key in table_keys]):
        if family.table in membership_tables:
            result.append(family)
            continue
        table_keys = grouped[family.table]
        ((function, _body),) = family.functions
        body = (
            "IF EXISTS (SELECT 1 FROM project_main_members main_member "
            "WHERE main_member.state = 'member' AND EXISTS (SELECT 1 FROM "
            "project_main_member_layers layer WHERE layer.branch_id = main_member.branch_id)) "
            "THEN\n"
            + "\n".join(_adopt(key, _LAYERED_MEMBERS) for key in table_keys)
            + "\nEND IF;\nRETURN NEW;"
        )
        result.append(
            TableTriggers(
                table=family.table, functions=((function, body),), triggers=family.triggers
            )
        )
    return result


_MEMBER_BRANCH = "adopt_branch"
_MEMBER_BRANCHES = "adopt_branches"
_MEMBER_ROWS = "FROM project_main_members main_member WHERE main_member.state = 'member'"
_LAYERED_MEMBER_ROWS = (
    f"{_MEMBER_ROWS} AND EXISTS (SELECT 1 FROM project_main_member_layers layer "
    "WHERE layer.branch_id = main_member.branch_id)"
)


def _adopt_v3(key: AdoptionKey) -> str:
    """Probe each member branch with the full unique key.

    Versions 1 and 2 matched the label with ``= ANY(ARRAY(...))``. When the
    label is not the key's first column, a custom plan applied that as a
    filter, so every probe walked the index range of the leading columns: on
    ``ontology_relationship_contributions`` that is every contribution of the
    project, on every inserted row. Here the label is a
    loop variable, so every key column is an equality and each probe is one
    unique-index lookup whatever plan Postgres picks.
    """

    loop = (
        f"FOREACH {_MEMBER_BRANCH} IN ARRAY {_MEMBER_BRANCHES} LOOP\n"
        f"{_probe(key, f'= {_MEMBER_BRANCH}')}\n"
        "END LOOP;"
    )
    return _when_present(key, loop)


def families_v3(
    keys: Iterable[AdoptionKey], membership_tables: Collection[str]
) -> list[TableTriggers]:
    """Version 3: version 2's adoption, each member probed by the full unique key.

    Which members a table adopts is unchanged from version 2: every member for
    ``membership_tables``, layered members elsewhere. Only the lookup changes
    (see :func:`_adopt_v3`). The member branches are read once per inserted
    row, in branch-id order; with none the trigger returns at once. Each
    member adds one unique-index probe per key, which stays cheap because a
    branch stays a ``member`` only until Main compaction folds it in.
    """

    grouped = group_by_table(keys)
    result = []
    for family in families([key for table_keys in grouped.values() for key in table_keys]):
        ((function, _body),) = family.functions
        member_rows = _MEMBER_ROWS if family.table in membership_tables else _LAYERED_MEMBER_ROWS
        body = (
            "DECLARE\n"
            f"{_MEMBER_BRANCH} uuid;\n"
            f"{_MEMBER_BRANCHES} uuid[] := ARRAY(SELECT main_member.branch_id {member_rows} "
            "ORDER BY main_member.branch_id);\n"
            "BEGIN\n"
            f"IF cardinality({_MEMBER_BRANCHES}) = 0 THEN\nRETURN NEW;\nEND IF;\n"
            + "\n".join(_adopt_v3(key) for key in grouped[family.table])
            + "\nEND;\nRETURN NEW;"
        )
        result.append(
            TableTriggers(
                table=family.table, functions=((function, body),), triggers=family.triggers
            )
        )
    return result
