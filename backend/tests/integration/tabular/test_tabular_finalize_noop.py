"""Inapplicable finalization phases must not enumerate the materialized entities."""

from unittest.mock import Mock

import pytest
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.tabular_mapping.common import MappingValidation
from backend.modules.ontology.tabular_mapping.materialization import postprocessing
from backend.modules.ontology.tabular_mapping.materialization.completion import (
    EntityProfileMaterializationSummary,
)
from backend.modules.ontology.tabular_mapping.materialization.state import MaterializedRows
from backend.tests.unit.operations.test_operational_state_ignition import _type
from backend.tests.unit.tabular.test_tabular_materialization_run_lifecycle import _queued_run

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("config", [None, {"enabled": True}, {"states": [{"name": "new"}]}])
@pytest.mark.parametrize("profile_mode", ["deferred", "inline"])
def test_finalize_skips_only_inapplicable_entity_scans(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    config: dict | None,
    profile_mode: str,
) -> None:
    run = _queued_run(db_session, project, suffix="-noop-finalize")
    mapping = db_session.get(TabularOntologyMapping, run.mapping_id)
    assert mapping is not None
    _type(db_session, project, "basketball_team", config=config)
    run.execution_options = {
        "large_run_policy": {"large_run": True},
        "profile_consolidation_cursor": "00000000-0000-0000-0000-000000000000",
    }
    rows = MaterializedRows(entity_count=450000)
    windows = Mock(return_value=iter([[mapping.id]]))
    monkeypatch.setattr(MaterializedRows, "entity_id_windows", windows)
    checkpoint = Mock()
    persist_timings = Mock()
    materializer = Mock(return_value=EntityProfileMaterializationSummary(1, 0, 0, 0))
    progress = Mock()
    timings: dict[str, float] = {}
    summary = postprocessing.finalize_materialized_entity_views(
        db_session,
        mapping=mapping,
        validation=MappingValidation(
            entity_type="basketball_team",
            identity_columns=["team_identity_key"],
            name_column=None,
            property_mappings=[],
            relationship_mappings=[],
            profile_consolidation_mode=profile_mode,
        ),
        tenant_id=project.tenant_id,
        row_result=rows,
        run=run,
        actor_id=None,
        profile_materializer=materializer,
        progress_callback=progress,
        stage_timings_sec=timings,
        phase_checkpoint=checkpoint,
        persist_stage_timings=persist_timings,
    )
    expected_pages = int(profile_mode != "deferred")
    assert windows.call_count == expected_pages
    assert materializer.call_count == expected_pages
    assert checkpoint.call_count == expected_pages
    assert persist_timings.call_count == expected_pages
    assert summary.profiles_materialized == expected_pages
    assert "profile_consolidation_cursor" not in run.execution_options
    progress.assert_any_call("initializing_object_states", 0, 0)
    if profile_mode == "deferred":
        progress.assert_any_call("materializing_profiles", 0, 0)
