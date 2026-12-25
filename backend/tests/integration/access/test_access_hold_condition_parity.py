"""The hold trigger's selector check never skips a rule the evaluator would apply (0925).

``lodge_private.access_condition_excludes`` lets a write skip holding a record
under a rule whose selector certainly excludes it. Skipping wrongly would show
new values under an access requirement that no longer applies, so every
condition the trigger decides is checked against ``predicate_matches``.
"""

from __future__ import annotations

import itertools
import json

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.modules.permissions.data_access.evaluation import predicate_matches
from backend.modules.permissions.data_access.rules import FieldPredicate

pytestmark = pytest.mark.integration


_ROW = {
    "id": "cccccccc-0000-4000-8000-000000000011",
    "display_name": "Payroll",
    "empty": "",
    "flag": True,
    "count": 3,
    "ratio": 0.5,
    "missing_value": None,
    "tags": ["a", "b"],
    "nested": {"key": "v", "deep": {"n": 1}},
    "properties": {"sheet": "private"},
    "asset_kind": "datatable",
    "_access_scope_id": "x",
}
_PATHS = [
    ("id",),
    ("display_name",),
    ("empty",),
    ("flag",),
    ("count",),
    ("ratio",),
    ("missing_value",),
    ("tags",),
    ("nested",),
    ("nested", "key"),
    ("nested", "deep", "n"),
    ("nested", "absent"),
    ("tags", "0"),
    ("absent",),
    ("properties", "sheet"),
    ("asset_kind",),
    ("_access_scope_id",),
]
_VALUE_SETS = [
    ("Payroll",),
    ("payroll",),
    ("",),
    (True,),
    (False,),
    (1,),
    (3,),
    (3.0,),
    (0.5,),
    ("a",),
    ("v", 1),
    ("cccccccc-0000-4000-8000-000000000011", "x"),
    ("true", "3"),
]


def _predicates() -> list[FieldPredicate]:
    predicates = [FieldPredicate(path=path, operator="exists") for path in _PATHS]
    for path, values in itertools.product(_PATHS, _VALUE_SETS):
        predicates.append(FieldPredicate(path=path, operator="in", values=values))
        predicates.append(FieldPredicate(path=path, operator="not_in", values=values))
        if len(values) == 1:
            predicates.append(FieldPredicate(path=path, operator="equals", values=values))
    return predicates


def test_sql_exclusion_never_excludes_a_record_the_evaluator_selects(owner_engine):
    """Soundness: whenever the trigger skips a rule, the Python evaluator agrees."""
    predicates = _predicates()
    with Session(owner_engine) as session:
        excluded = dict(
            session.execute(
                text(
                    "SELECT t.position - 1, lodge_private.access_condition_excludes("
                    "t.condition, CAST(:row AS jsonb)) FROM jsonb_array_elements("
                    "CAST(:conditions AS jsonb)) WITH ORDINALITY AS t(condition, position)"
                ),
                {
                    "row": json.dumps(_ROW),
                    "conditions": json.dumps([p.model_dump(mode="json") for p in predicates]),
                },
            ).all()
        )
    assert len(excluded) == len(predicates)
    unsound = [
        predicate
        for index, predicate in enumerate(predicates)
        if excluded[index] and predicate_matches(_ROW, predicate)
    ]
    assert unsound == []
    # The check is useful, not just safe: it settles most string and missing cases.
    assert sum(excluded.values()) > len(predicates) // 4
    by_name = {(p.path, p.operator, p.values): excluded[i] for i, p in enumerate(predicates)}
    assert by_name[(("display_name",), "equals", ("payroll",))] is True
    assert by_name[(("absent",), "exists", ())] is True
    # Loader-added and property fields are never decided from the row.
    assert by_name[(("properties", "sheet"), "equals", ("payroll",))] is False
    assert by_name[(("asset_kind",), "equals", ("payroll",))] is False
    assert by_name[(("_access_scope_id",), "equals", ("payroll",))] is False


def test_fields_the_loader_adds_are_never_decided_from_the_row(owner_engine):
    """The trigger row lacks the fields the record loader adds, hides or replaces.

    A missing field fails `exists`, so a field the SQL list forgot would be
    excluded here. Adding a field to the loader without adding it to
    access_condition_excludes fails this test.
    """
    from backend.modules.permissions.data_access.record_source import (
        _ADDED_BY_KIND,
        _ADDED_FIELDS,
        HIDDEN_COLUMNS,
    )

    loader_fields = (
        set(HIDDEN_COLUMNS)
        | set(_ADDED_FIELDS)
        | set().union(*_ADDED_BY_KIND.values())
        | {"_access_scope_id"}
    )
    with Session(owner_engine) as session:
        decided = {
            name
            for name in sorted(loader_fields)
            if session.scalar(
                text(
                    "SELECT lodge_private.access_condition_excludes("
                    "jsonb_build_object('path',jsonb_build_array(CAST(:name AS text)),"
                    "'operator','exists'),'{}'::jsonb)"
                ),
                {"name": name},
            )
        }
    assert decided == set()
