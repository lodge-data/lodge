from __future__ import annotations

import uuid

import pytest
from sqlalchemy.dialects import postgresql

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.modules.ontology.tabular_mapping.materialization.target_query import (
    relationship_target_endpoint_query,
)


def _sql(*, tenant_id: uuid.UUID | None) -> str:
    return str(
        relationship_target_endpoint_query(tenant_id=tenant_id).compile(
            dialect=postgresql.dialect()
        )
    ).lower()


def test_main_target_query_is_a_per_key_exact_scope_probe() -> None:
    sql = _sql(tenant_id=uuid.uuid4())

    assert "requested as materialized" in sql
    assert "join lateral" in sql
    assert "contribution.row_key = requested.row_key" in sql
    assert "contribution.project_branch_id is null" in sql
    assert "order by contribution.updated_at desc, contribution.id desc" in sql
    assert "join entities candidate_entity" in sql
    probe = sql[sql.index("requested as materialized") :]
    assert probe.index("candidate_entity.archived_at is null") < probe.index("order by")
    assert "candidate_entity.tenant_id = %(tenant_id)s" in sql
    assert "candidate_entity.project_id = %(project_id)s" in sql
    # An archived contribution entity follows its merge to the canonical in
    # the active revision; the canonical must itself pass the active filter.
    assert "from effective_revision_memberships membership" in sql
    assert "contributed_entity.archived_at is not null" in sql
    assert "membership.member_entity_id = contribution.entity_id" in sql
    canonical_at = sql.index("merged.canonical_entity_id")
    assert canonical_at < sql.index("candidate_entity.archived_at is null")
    assert "%(active_revision_id)s" in sql
    assert "entity_row" not in sql
    assert "fallback_entity" not in sql
    assert "distinct on" not in sql
    assert "case" not in sql


def test_branch_target_query_probes_branch_then_main_without_global_sort() -> None:
    with selected_branch_scope(uuid.uuid4()):
        sql = _sql(tenant_id=None)

    # Two exact-scope arms (branch then Main). Entity eligibility is inside
    # each ordered candidate set, before LIMIT chooses the newest row.
    # Branch then Main arms, each with its own merge-follow probe.
    assert sql.count("left join lateral") == 4
    assert "contribution.project_branch_id = %(current_project_branch_id)s" in sql
    assert "contribution.project_branch_id is null" in sql
    assert "branch_target.entity_id is null" in sql
    assert "contribution.tenant_id is null" in sql
    assert "candidate_entity.archived_at is null" in sql
    assert "entity_row" not in sql
    assert "fallback_entity" not in sql
    assert "distinct on" not in sql
    assert "case" not in sql


def test_target_query_rejects_untrusted_temporary_table_names() -> None:
    with pytest.raises(ValueError, match="invalid relationship target key table"):
        relationship_target_endpoint_query(
            tenant_id=uuid.uuid4(),
            temporary_key_table="tmp_tabular_target_row_keys_x; DROP TABLE entities",
        )
