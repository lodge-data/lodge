"""Which unique keys the Main member adoption triggers cover, and installing them.

Keys are derived from model metadata: every unique index, unique constraint or
primary key of a layered table (``core/project_branches/merge_classes.py``) that
includes the table's label, ``project_branch_id`` or its namespace column. A
key on the nullable ``project_branch_id`` counts only when it is NULLS NOT
DISTINCT; otherwise Main rows never conflict on it. A partial key must be
limited by ``col IS NOT NULL`` terms, the only predicate the trigger can
evaluate on the new row; any other predicate needs its keys declared in
:data:`MANUAL_ADOPTION_KEYS`.

The triggers cover every layered table. Outside the merge-in-place tables
(``MERGE_IN_PLACE_TABLES``) the installed triggers adopt only members with a
``project_main_member_layers`` row (``families_v3``). The retired membership
merge left members without one; every merge now writes it, so each trigger
family adopts every member.

The trigger DDL is frozen in ``backend/migrations/adoption_triggers.py``;
migrations install their own snapshot of the keys through it.
:func:`adoption_trigger_drift` compares the derived keys with what a database
has installed, and tests built with ``create_all`` call
:func:`install_adoption_triggers`.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
from functools import cache
from typing import Any

from sqlalchemy import Column, Table, UniqueConstraint, text
from sqlmodel import Session, SQLModel

from backend.core.project_branches.merge_classes import LAYERED_TABLES, MERGE_IN_PLACE_TABLES
from backend.migrations.adoption_triggers import (
    FUNCTION_PREFIX,
    TRIGGER_PREFIX,
    AdoptionKey,
    families_v3,
)
from backend.migrations.generated_triggers import (
    function_source,
    install_statements,
    installed_function_sources,
    installed_trigger_tables,
)
from backend.models.registry import register_models

_LABEL = "project_branch_id"
_PRESENT = re.compile(r"^\(*\s*(?:\w+\.)?\"?(\w+)\"?\s+IS\s+NOT\s+NULL\s*\)*$", re.IGNORECASE)

#: Keys whose index predicate the generator cannot read, by index name. The
#: value replaces what would be derived; ``()`` leaves the index uncovered.
MANUAL_ADOPTION_KEYS: dict[str, tuple[AdoptionKey, ...]] = {}


def _labelled_keys(table: Table) -> Iterator[tuple[str, list[object], bool, object]]:
    """``(name, key expressions, nulls not distinct, predicate)`` per unique key."""

    for index in table.indexes:
        if index.unique:
            options = index.dialect_options["postgresql"]
            yield (
                str(index.name),
                list(index.expressions),
                bool(options.get("nulls_not_distinct")),
                options.get("where"),
            )
    for constraint in table.constraints:
        if isinstance(constraint, UniqueConstraint):
            options = constraint.dialect_options["postgresql"]
            nulls_not_distinct = bool(options.get("nulls_not_distinct"))
            yield str(constraint.name), list(constraint.columns), nulls_not_distinct, None
    if table.primary_key.columns:
        name = table.primary_key.name or f"{table.name}_pkey"
        yield str(name), list(table.primary_key.columns), True, None


def _present_columns(table: Table, name: str, predicate: object) -> tuple[str, ...]:
    if predicate is None:
        return ()
    terms = re.split(r"\s+AND\s+", str(predicate).strip(), flags=re.IGNORECASE)
    matches = [_PRESENT.match(term.strip()) for term in terms]
    if not all(matches):
        raise ValueError(
            f"{table.name}.{name}: unique key predicate {str(predicate)!r} is not a "
            "conjunction of `col IS NOT NULL`, so the adoption trigger cannot evaluate "
            "it; declare the key's adoption keys by hand in MANUAL_ADOPTION_KEYS "
            "(backend/modules/project_branches/adoption_triggers.py)"
        )
    return tuple(match.group(1) for match in matches if match)


def adoption_keys_for(table: Table, label: str) -> tuple[AdoptionKey, ...]:
    """Every unique key of ``table`` that includes ``label``, as adoption keys."""

    keys: list[AdoptionKey] = []
    for name, expressions, nulls_not_distinct, predicate in _labelled_keys(table):
        if name in MANUAL_ADOPTION_KEYS:
            keys += MANUAL_ADOPTION_KEYS[name]
            continue
        columns = [expression for expression in expressions if isinstance(expression, Column)]
        if label not in {column.name for column in columns}:
            continue
        if len(columns) != len(expressions):
            raise ValueError(
                f"{table.name}.{name}: expression unique keys need their adoption keys "
                "declared by hand in MANUAL_ADOPTION_KEYS"
            )
        if table.c[label].nullable and not nulls_not_distinct:
            continue
        present = list(_present_columns(table, name, predicate))
        others = [column for column in columns if column.name != label]
        if not nulls_not_distinct:
            present += [c.name for c in others if c.nullable and c.name not in present]
        keys.append(
            AdoptionKey(
                table=table.name,
                name=name,
                label=label,
                columns=tuple(column.name for column in others),
                present=tuple(present),
                nullable=tuple(c.name for c in others if c.nullable and c.name not in present),
            )
        )
    return tuple(sorted(keys))


def _keys(tables: Iterable[str]) -> tuple[AdoptionKey, ...]:
    register_models()
    return tuple(
        key
        for table in sorted(tables)
        for key in adoption_keys_for(
            SQLModel.metadata.tables[table], LAYERED_TABLES[table].namespace_column or _LABEL
        )
    )


@cache
def layered_adoption_keys() -> tuple[AdoptionKey, ...]:
    """The adoption keys of every layered table."""

    return _keys(LAYERED_TABLES)


@cache
def derived_adoption_keys() -> tuple[AdoptionKey, ...]:
    """The keys the installed family must cover: every layered table's."""

    return layered_adoption_keys()


def adoption_families(keys: Iterable[AdoptionKey]) -> list[Any]:
    """The installed trigger family for ``keys`` (see ``families_v3``)."""

    return families_v3(keys, MERGE_IN_PLACE_TABLES)


def adoption_trigger_drift(session: Session) -> dict[str, str]:
    """Functions and triggers that differ from the derived family, by name.

    Empty when the database has exactly the adoption triggers the current
    metadata calls for.
    """

    connection = session.connection()
    generated = adoption_families(derived_adoption_keys())
    expected = {name: function_source(body) for f in generated for name, body in f.functions}
    installed = installed_function_sources(connection, FUNCTION_PREFIX)
    drift = {
        name: "missing" if name not in installed else "stale" if name not in expected else "differs"
        for name in expected.keys() | installed.keys()
        if expected.get(name) != installed.get(name)
    }
    triggers = {(f.table, name) for f in generated for name, _clause in f.triggers}
    present = {
        (table, name)
        for table, names in installed_trigger_tables(connection, TRIGGER_PREFIX).items()
        for name in names
    }
    drift.update({name: "missing" for _table, name in triggers - present})
    drift.update({name: "stale" for _table, name in present - triggers})
    return drift


def install_adoption_triggers(session: Session, keys: Iterable[AdoptionKey] | None = None) -> None:
    """Install the family on a ``create_all`` schema (tests, scratch databases)."""

    chosen = derived_adoption_keys() if keys is None else keys
    for statement in install_statements(adoption_families(chosen)):
        session.exec(text(statement))  # type: ignore[call-overload]


__all__ = [
    "MANUAL_ADOPTION_KEYS",
    "AdoptionKey",
    "adoption_families",
    "adoption_keys_for",
    "adoption_trigger_drift",
    "derived_adoption_keys",
    "install_adoption_triggers",
    "layered_adoption_keys",
]
