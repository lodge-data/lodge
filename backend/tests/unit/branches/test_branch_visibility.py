"""The visibility helpers emit exactly the predicates call sites wrote by hand."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy.dialects import postgresql

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.ontology.branch_visibility import (
    branch_owned_sql,
    is_main_owned,
    is_owned_by,
    main_owned_clause,
    main_owned_sql,
    not_main_owned_sql,
    owned_by_clause,
    same_scope_sql,
    scope_owned_sql,
)
from backend.models.knowledge.entities import Entity
from backend.models.tables.data_tables import DataTable


def _sql(clause) -> str:
    return str(clause.compile(dialect=postgresql.dialect()))


def test_raw_sql_predicates_match_the_hand_written_forms() -> None:
    assert main_owned_sql("e") == "e.project_branch_id IS NULL"
    assert main_owned_sql(None) == "project_branch_id IS NULL"
    assert main_owned_sql("b", column="branch_scope_id") == "b.branch_scope_id IS NULL"
    assert not_main_owned_sql("e") == "e.project_branch_id IS NOT NULL"
    assert (
        same_scope_sql("a.project_branch_id", "b.project_branch_id")
        == "a.project_branch_id IS NOT DISTINCT FROM b.project_branch_id"
    )


def test_branch_owner_column_is_a_validated_identifier() -> None:
    assert branch_owned_sql("e", owner_alias="owner") == "e.project_branch_id = owner.branch_id"
    assert branch_owned_sql(None, owner_alias="o", owner_column="id") == "project_branch_id = o.id"
    with pytest.raises(ValueError):
        branch_owned_sql("e", owner_alias="owner; DROP TABLE entities")
    with pytest.raises(ValueError):
        branch_owned_sql("e", owner_alias="owner", owner_column="id OR TRUE")


def test_scope_owned_sql_follows_the_selected_branch() -> None:
    with selected_branch_scope(None):
        assert scope_owned_sql("e") == "e.project_branch_id IS NULL"
    with selected_branch_scope(uuid.uuid4()):
        assert scope_owned_sql("e") == "e.project_branch_id = :project_branch_id"
        assert scope_owned_sql("e", param="branch_id") == "e.project_branch_id = :branch_id"


def test_orm_clauses_accept_a_model_or_its_column() -> None:
    assert _sql(main_owned_clause(DataTable)) == "data_tables.project_branch_id IS NULL"
    assert _sql(main_owned_clause(DataTable.project_branch_id)) == (
        "data_tables.project_branch_id IS NULL"
    )
    assert _sql(owned_by_clause(DataTable, None)) == "data_tables.project_branch_id IS NULL"
    assert _sql(owned_by_clause(Entity, uuid.uuid4())) == (
        "entities.project_branch_id = %(project_branch_id_1)s::UUID"
    )
    layered_members = (
        "ARRAY(SELECT main_member.branch_id FROM project_main_members main_member "
        "WHERE main_member.state = 'member')"
    )
    assert _sql(main_owned_clause(Entity)) == _sql(main_owned_clause(Entity.project_branch_id))
    assert _sql(main_owned_clause(Entity)) == (
        "entities.project_branch_id IS NULL OR "
        f"entities.project_branch_id = any({layered_members}) AND "
        f"(ARRAY[entities.project_branch_id] <@ {layered_members})"
    )


def test_python_ownership_checks() -> None:
    branch = uuid.uuid4()
    main_row = SimpleNamespace(project_branch_id=None)
    branch_row = SimpleNamespace(project_branch_id=branch)
    assert is_main_owned(main_row) and not is_main_owned(branch_row)
    assert is_owned_by(branch_row, branch) and is_owned_by(main_row, None)
    assert not is_owned_by(main_row, branch)
