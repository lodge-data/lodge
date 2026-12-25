"""Frozen DDL for trigger families generated from a column snapshot.

A family is a set of plpgsql functions and triggers derived per table from a
snapshot of ``(table, column, ...)`` specs. A migration holds the snapshot at
its revision and installs it through a builder here, so replaying an old
migration always produces the SQL it shipped with. Runtime code derives the
current specs from model metadata and compares them with what the database
has installed (:func:`installed_trigger_tables`), which is how a new table
that no migration covers is caught.

Append-only: a family whose SQL must change gets a new builder, and the
migrations that used the old one keep calling it.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, TypeVar

import sqlalchemy as sa

_Spec = TypeVar("_Spec", bound=tuple[Any, ...])


@dataclass(frozen=True)
class TableTriggers:
    """Everything one table carries for one family."""

    table: str
    #: ``(function name, plpgsql body)``; the body runs between BEGIN and END.
    functions: tuple[tuple[str, str], ...]
    #: ``(trigger name, clause)``; the clause follows ``CREATE TRIGGER <name>``.
    triggers: tuple[tuple[str, str], ...]


def identifier(name: str) -> str:
    """Reject names Postgres would truncate (NAMEDATALEN - 1 = 63)."""

    if len(name) > 63:
        raise ValueError(f"identifier too long: {name}")
    return name


def function_source(body: str) -> str:
    """The source Postgres stores (``pg_proc.prosrc``) for a family function body."""

    return f"\nBEGIN\n{body}\nEND;\n"


def install_statements(families: Iterable[TableTriggers]) -> list[str]:
    """Idempotent DDL: replace every function, recreate every trigger."""

    statements: list[str] = []
    for family in families:
        for function, body in family.functions:
            statements.append(
                f"CREATE OR REPLACE FUNCTION {function}() RETURNS trigger "
                f"LANGUAGE plpgsql AS $${function_source(body)}$$"
            )
        for trigger, clause in family.triggers:
            statements += [
                f"DROP TRIGGER IF EXISTS {trigger} ON {family.table}",
                f"CREATE TRIGGER {trigger} {clause}",
            ]
    return statements


def drop_statements(families: Iterable[TableTriggers]) -> list[str]:
    statements: list[str] = []
    for family in families:
        statements += [
            f"DROP TRIGGER IF EXISTS {trigger} ON {family.table}"
            for trigger, _clause in family.triggers
        ]
        statements += [f"DROP FUNCTION IF EXISTS {function}()" for function, _ in family.functions]
    return statements


def installed_trigger_tables(
    connection: sa.engine.Connection, trigger_prefix: str
) -> dict[str, frozenset[str]]:
    """Installed triggers whose name starts with ``trigger_prefix``, by table."""

    rows = connection.execute(
        sa.text(
            "SELECT tgrelid::regclass::text, tgname FROM pg_trigger "
            "WHERE NOT tgisinternal AND starts_with(tgname, :prefix)"
        ),
        {"prefix": trigger_prefix},
    ).all()
    found: dict[str, set[str]] = {}
    for table, trigger in rows:
        found.setdefault(table, set()).add(trigger)
    return {table: frozenset(names) for table, names in found.items()}


def installed_function_sources(
    connection: sa.engine.Connection, function_prefix: str
) -> dict[str, str]:
    """Source of every installed function whose name starts with ``function_prefix``."""

    rows = connection.execute(
        sa.text("SELECT proname, prosrc FROM pg_proc WHERE starts_with(proname, :prefix)"),
        {"prefix": function_prefix},
    ).all()
    return {name: source for name, source in rows}


def group_by_table(specs: Iterable[_Spec]) -> dict[str, list[_Spec]]:
    """Specs whose first field is the table name, grouped and sorted."""

    grouped: dict[str, list[_Spec]] = {}
    for spec in sorted(specs):
        grouped.setdefault(spec[0], []).append(spec)
    return grouped
