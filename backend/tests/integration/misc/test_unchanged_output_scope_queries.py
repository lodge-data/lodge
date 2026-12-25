"""Constant output scopes use indexable equality without widening Main reads."""

import uuid
from itertools import count

import pytest
from sqlalchemy import event

from backend.core.observability import sql_operation_counter as sql_counter
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import EntityIdentifierClaim, IdentityNamespace
from backend.models.project_branches import ProjectBranch
from backend.models.tables.tabular_ontology import EntityTabularContribution
from backend.modules.ontology.tabular_mapping.materialization.state import MaterializedRows
from backend.modules.ontology.tabular_mapping.materialization.unchanged_outputs import (
    CONTRIBUTION_COLUMNS,
    _entity_equal,
    _equal,
    _filter_by_id,
    _filter_claims,
)
from backend.tests.unit.ontology.identity_resolution_source_contract_helpers import (
    source_entity,
    source_mapping,
)
from backend.tests.unit.apps.test_stage26_bounded_cleanup import _contribution, _run

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("on_branch", [False, True])
def test_exact_comparison_uses_indexable_scopes_and_preserves_null_isolation(
    db_session, project, on_branch, monkeypatch
):
    branch = ProjectBranch(
        project_id=project.id, tenant_id=project.tenant_id, name="Comparison scope"
    )
    db_session.add(branch)
    db_session.commit()
    branch_id = branch.id
    scope = branch_id if on_branch else None
    with selected_branch_scope(scope):
        table, mapping = source_mapping(
            db_session, project, entity_type="thing", identity_columns=["id"]
        )
        run = _run(db_session, project, table.id, mapping.id)
        entity = source_entity(
            project, table_id=table.id, name="Thing", identity={"id": "1"}, entity_type="thing"
        )
        entity.aliases = ["Thing"]
        namespace = IdentityNamespace(
            name="comparison_" + uuid.uuid4().hex, display_name="Comparison"
        )
        db_session.add_all([entity, namespace])
        db_session.flush()
        contribution = _contribution(
            db_session, project, table.id, mapping.id, run.id, entity.id, "1"
        )
        claim = EntityIdentifierClaim(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=scope,
            entity_id=entity.id,
            entity_type_name="thing",
            namespace_id=namespace.id,
            namespace_name=namespace.name,
            raw_value="1",
            normalized_value="1",
            source_asset_kind="datatable",
            source_asset_id=table.id,
            source_locator={"row_key": "1"},
            entity_tabular_contribution_id=contribution.id,
            metadata_json={
                "source": "tabular_mapping.identity_resolution",
                "mapping_id": str(mapping.id),
                "source_column": "id",
            },
        )
        db_session.add(claim)
        db_session.commit()
        for obj in (entity, contribution, claim):
            db_session.refresh(obj)
        entity_value, contribution_value, claim_value = (
            entity.model_dump(),
            contribution.model_dump(),
            claim.model_dump(),
        )
        statements = []

        def record(_conn, _cursor, statement, _params, _context, _executemany):
            if statement.startswith("SELECT"):
                statements.append(statement)

        connection = db_session.connection()
        result = MaterializedRows()
        event.listen(connection, "before_cursor_execute", record)
        try:
            entity_values, contribution_values, claim_values = (
                [entity_value],
                [contribution_value],
                [claim_value],
            )
            assert _filter_by_id(db_session, entity_values, Entity, _entity_equal) == 1
            assert (
                _filter_by_id(
                    db_session,
                    contribution_values,
                    EntityTabularContribution,
                    lambda old, new: all(
                        _equal(old[key], new[key]) for key in CONTRIBUTION_COLUMNS
                    ),
                )
                == 1
            )
            sql_counter.activate_sql_counter()
            try:
                with monkeypatch.context() as patch:
                    clock = count()
                    patch.setattr(sql_counter, "perf_counter", lambda: float(next(clock)))
                    assert _filter_claims(db_session, claim_values, result) == 1
                    # One execute plus the result page and exhaustion fetch.
                    assert sql_counter.sql_counter_snapshot() == (1, 3.0)
            finally:
                sql_counter.reset_sql_counter()
            assert entity_values == contribution_values == claim_values == []
        finally:
            event.remove(connection, "before_cursor_execute", record)
        assert len(statements) == 3
        for statement in statements:
            where = statement.split("WHERE", 1)[1]
            assert "IS NOT DISTINCT FROM" not in where
            assert "project_id =" in where
            assert ("project_branch_id =" if on_branch else "project_branch_id IS NULL") in where
        assert "FOR NO KEY UPDATE" in statements[0]
        assert "FOR NO KEY UPDATE" in statements[1]
        # An existing id or claim identity cannot borrow evidence from the
        # opposite scope, including a branch request pointed at a Main row.
        other_scope = None if on_branch else branch_id
        wrong_entity = [{**entity_value, "project_branch_id": other_scope}]
        wrong_contribution = [{**contribution_value, "project_branch_id": other_scope}]
        wrong_claim = [{**claim_value, "project_branch_id": other_scope}]
        assert _filter_by_id(db_session, wrong_entity, Entity, _entity_equal) == 0
        assert (
            _filter_by_id(
                db_session,
                wrong_contribution,
                EntityTabularContribution,
                lambda old, new: all(_equal(old[key], new[key]) for key in CONTRIBUTION_COLUMNS),
            )
            == 0
        )
        assert _filter_claims(db_session, wrong_claim, result) == 0
        assert len(wrong_entity) == len(wrong_contribution) == len(wrong_claim) == 1
