"""Every column that names an entity declares what a merge does to it.

A merge leaves the merged-away row in place behind a revision membership. A
fact attached to that row survives only if the survivor's readers follow the
membership, so a column nobody declared is a fact a merge can silently lose.
The columns come from the migrated schema, not from a list kept by hand.
"""

from __future__ import annotations

import importlib
import uuid

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.modules.ontology.entity_fact_registry import (
    ENTITY_FACT_TABLES,
    FactBehaviour,
)
from backend.modules.ontology.fact_parity import count_entity_facts

pytestmark = pytest.mark.integration

_ENTITY_COLUMNS = """
select c.conrelid::regclass::text as table_name, a.attname as column_name
from pg_constraint c
join pg_attribute a on a.attrelid = c.conrelid and a.attnum = any(c.conkey)
where c.contype = 'f' and c.confrelid = 'public.entities'::regclass
union
select col.table_name, col.column_name
from information_schema.columns col
join information_schema.tables tab
  on tab.table_schema = col.table_schema and tab.table_name = col.table_name
where col.table_schema = 'public'
  and tab.table_type = 'BASE TABLE'
  and (col.column_name like '%entity\\_id' or col.column_name like '%entity\\_ids')
union
select kind.table_name, kind.column_name
from information_schema.columns kind
join information_schema.tables tab
  on tab.table_schema = kind.table_schema and tab.table_name = kind.table_name
join information_schema.columns ref
  on ref.table_schema = kind.table_schema
 and ref.table_name = kind.table_name
 and ref.column_name = left(kind.column_name, length(kind.column_name) - 5) || '_id'
 and ref.data_type = 'uuid'
where kind.table_schema = 'public'
  and tab.table_type = 'BASE TABLE'
  and right(kind.column_name, 5) = '_kind'
"""

_NEEDS_READER = {FactBehaviour.READ_THROUGH, FactBehaviour.FOLD_AT_APPLY}


def _schema_columns(session: Session) -> set[tuple[str, str]]:
    return {(row.table_name, row.column_name) for row in session.execute(text(_ENTITY_COLUMNS))}


def test_every_entity_column_is_declared(db_session: Session) -> None:
    declared = {(fact.table, fact.column) for fact in ENTITY_FACT_TABLES}
    undeclared = sorted(_schema_columns(db_session) - declared)
    assert not undeclared, (
        "These columns name an entity but ENTITY_FACT_TABLES does not say what "
        "a merge does to them. Declare each in "
        "backend/modules/ontology/entity_fact_registry.py: "
        + ", ".join(f"{table}.{column}" for table, column in undeclared)
    )


def test_every_declared_column_exists(db_session: Session) -> None:
    stale = sorted(
        {(fact.table, fact.column) for fact in ENTITY_FACT_TABLES} - _schema_columns(db_session)
    )
    assert not stale, "Declared columns missing from the schema: " + ", ".join(
        f"{table}.{column}" for table, column in stale
    )


def test_each_column_is_declared_once() -> None:
    keys = [(fact.table, fact.column) for fact in ENTITY_FACT_TABLES]
    assert len(keys) == len(set(keys))


def _resolves(dotted: str) -> bool:
    module_name, _, attribute = dotted.rpartition(".")
    if not module_name:
        return False
    try:
        module = importlib.import_module(module_name)
    except ImportError:
        return False
    return callable(getattr(module, attribute, None))


def test_every_carried_fact_names_its_reader() -> None:
    missing = sorted(
        f"{fact.table}.{fact.column} ({fact.reader or 'no reader'})"
        for fact in ENTITY_FACT_TABLES
        if fact.behaviour in _NEEDS_READER and not _resolves(fact.reader)
    )
    assert not missing, (
        "These facts stay on a merged-away entity, but no reader carries them "
        "to the survivor, so a merge hides them: " + ", ".join(missing)
    )


def test_uncarried_facts_say_why() -> None:
    unexplained = sorted(
        f"{fact.table}.{fact.column}"
        for fact in ENTITY_FACT_TABLES
        if fact.behaviour
        in {
            FactBehaviour.DERIVED,
            FactBehaviour.HISTORICAL,
            FactBehaviour.NOT_AN_ENTITY,
            FactBehaviour.STAYS_ON_MEMBER,
        }
        and not fact.note
    )
    assert not unexplained, "Declare a reason for: " + ", ".join(unexplained)


def test_the_parity_gate_can_count_every_kept_fact(db_session: Session) -> None:
    """Activation counts these columns; one it cannot query would stop every merge."""

    counts = count_entity_facts(db_session, [uuid.uuid4()], include_history=True)
    assert counts == {}
