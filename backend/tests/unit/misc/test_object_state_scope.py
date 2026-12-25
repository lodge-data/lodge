"""A branch must not see an object in two states at once.

``ontology_object_states`` is NOT in ``EXACT_BRANCH_SCOPE_TABLES`` -- only its
transition log is -- so it gets the OVERLAY predicate: "Main OR this branch".
That is right for a branch built on top of Main, and wrong the moment both
rows exist for one entity, which is exactly what happens when a branch moves
an object: Main's old row is still underneath it and both match.

The failure is not a missing row and not a forbidden one. It is a DOUBLED row,
which is why these assert on the shape of the predicate rather than only on a
count: a test that checked "did I get results" passes straight through the
bug, and the map then colours one facility two states with whichever arrived
last winning.
"""

from __future__ import annotations

import uuid

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.modules.ontology.operations.state_scope import object_state_scope_sql


def _normalized(sql: str) -> str:
    return " ".join(sql.split())


class TestOutsideABranch:
    def test_only_main_rows_are_visible(self) -> None:
        sql = _normalized(object_state_scope_sql("state"))
        assert "state.project_branch_id IS NULL" in sql
        # No shadow probe is needed when there is no branch to shadow with.
        assert "NOT EXISTS" not in sql

    def test_scope_is_stated_on_the_base_table(self) -> None:
        # Every term has to be a searchable predicate on
        # ``ontology_object_states`` itself, or the unique index cannot serve
        # the lookup the route does per id.
        sql = _normalized(object_state_scope_sql("state"))
        assert "state.project_id = :project_id" in sql

    def test_the_tenant_test_stays_btree_searchable(self) -> None:
        # Spelled out rather than ``IS NOT DISTINCT FROM``: that operator is
        # not btree-searchable, so it would break the leading
        # ``(tenant_id, entity_id)`` pair of uq_ontology_object_state_entity
        # at its first column.
        sql = _normalized(object_state_scope_sql("state"))
        assert "IS NOT DISTINCT FROM" not in sql
        assert ":tenant_id IS NULL AND state.tenant_id IS NULL" in sql


class TestInsideABranch:
    def test_a_branch_row_shadows_its_main_row(self) -> None:
        branch = uuid.uuid4()
        with selected_branch_scope(branch):
            sql = _normalized(object_state_scope_sql("state"))

        # Both halves of the overlay.
        assert "state.project_branch_id = :current_project_branch_id" in sql
        assert "state.project_branch_id IS NULL" in sql
        # And the anti-join that stops them BOTH matching for one entity.
        assert "NOT EXISTS" in sql
        assert "FROM ontology_object_states shadow" in sql
        assert "shadow.entity_id = state.entity_id" in sql

    def test_the_shadow_probe_carries_no_predicate_beyond_identity(self) -> None:
        """The single most important property in this module.

        Add the caller's filters to the anti-join -- a state name, a type, a
        time bound -- and a branch row that fails them stops shadowing its Main
        counterpart, so Main's answer reappears as the branch's. The subquery
        must test identity and branch, and nothing else.
        """

        branch = uuid.uuid4()
        with selected_branch_scope(branch):
            sql = _normalized(object_state_scope_sql("state"))

        start = sql.index("NOT EXISTS")
        subquery = sql[start : sql.index(")", sql.index("shadow.project_branch_id"))]
        # Exactly two conditions: the entity, and the branch.
        assert subquery.count(" AND ") == 1
        assert "shadow.entity_id = state.entity_id" in subquery
        assert "shadow.project_branch_id = :current_project_branch_id" in subquery
        # Nothing about what the row SAYS.
        for leaked in ("shadow.state", "shadow.entity_type", "shadow.state_entered_at"):
            assert leaked not in subquery

    def test_the_alias_is_honoured_everywhere(self) -> None:
        # The route joins ``entities`` alongside, so a hardcoded alias would
        # silently scope the wrong table.
        with selected_branch_scope(uuid.uuid4()):
            sql = _normalized(object_state_scope_sql("os"))
        assert "os.project_id = :project_id" in sql
        assert "shadow.entity_id = os.entity_id" in sql
        assert "state." not in sql


def test_the_rule_matches_the_placement_scope_it_was_modelled_on() -> None:
    """The two are deliberately the same rule, and drift between them is the
    bug both docstrings describe as hardest to notice.

    Compared structurally rather than textually: the tables differ, so this
    asserts that the shape -- overlay plus identity-only anti-join -- is the
    same one placements use.
    """

    from backend.modules.ontology.geo.containment import placement_scope_sql

    with selected_branch_scope(uuid.uuid4()):
        states = _normalized(object_state_scope_sql("a"))
        placements = _normalized(placement_scope_sql("a"))

    assert states.replace("ontology_object_states", "T") == placements.replace(
        "entity_geo_positions", "T"
    )
