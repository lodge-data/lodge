from __future__ import annotations

import inspect

from backend.core.ontology import branch_scope
from backend.models.project_branches import ProjectBranchChange
from backend.modules.ontology.identity_resolution.claims import set_based
from backend.modules.ontology.identity_resolution.hard_ids import candidate_spool_sql


def test_branch_overlay_queries_have_their_exact_composite_access_path() -> None:
    indexes = {index.name: index for index in ProjectBranchChange.__table__.indexes}
    overlay = indexes["ix_project_branch_changes_overlay_lookup"]

    assert [column.name for column in overlay.columns] == [
        "branch_id",
        "resource_kind",
        "logical_resource_id",
    ]
    helper_source = inspect.getsource(branch_scope.branch_resource_overlay_predicate_sql)
    assert "branch_change.branch_id" in helper_source
    assert "branch_change.resource_kind" in helper_source
    assert "branch_change.logical_resource_id" in helper_source

    assert "branch_resource_overlay_predicate_sql" in inspect.getsource(
        set_based.try_backfill_flat_configured_property_claims
    )
    assert "project_branch_changes" in candidate_spool_sql.HAS_INCOMPATIBLE_ENDPOINT_REQUIREMENT_SQL
