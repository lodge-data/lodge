"""The ontology control's pause_table_mapping and resume_table_mapping actions."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.tests.core.agent.test_ontology_tabular_controls import (
    _control_tool,
    _run,
    _vendors_table,
    patched_rows,  # noqa: F401 - fixture
)
from backend.tests.support.materialization_dispatch import dispatches  # noqa: F401 - fixture

pytestmark = [pytest.mark.unit, pytest.mark.usefixtures("native_scratch_for_small_tests")]


def test_pause_and_resume_table_mapping_keep_it_active_and_manually_runnable(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
    patched_rows,  # noqa: F811
    dispatches,  # noqa: F811
) -> None:
    table = _vendors_table(db_session, project)
    tool = _control_tool(session_factory, db_session, project, admin_user)
    mapping = _run(
        tool,
        {
            "action": "create_table_mapping",
            "datatable_id": str(table.id),
            "mapping_config": {
                "entity_type": "vendor",
                "identity_columns": ["vendor_id"],
                "aggregation": "row_per_entity",
                "name_column": "vendor_name",
                "property_mappings": [{"column": "service", "property": "service"}],
            },
        },
    )
    assert "error" not in mapping, mapping
    mapping_id = uuid.UUID(mapping["mapping_id"])

    paused = _run(tool, {"action": "pause_table_mapping", "mapping_id": str(mapping_id)})

    assert "error" not in paused, paused
    assert paused["status"] == "active"
    assert paused["automatic_refresh_paused"] is True
    row = db_session.get(TabularOntologyMapping, mapping_id)
    db_session.refresh(row)
    assert row.automatic_refresh_paused_at is not None
    assert row.automatic_refresh_paused_by == admin_user.id
    listed = _run(tool, {"action": "list_table_mappings"})
    assert any(
        item["mapping_id"] == str(mapping_id) and item["automatic_refresh_paused"]
        for item in listed["mappings"]
    ), listed

    # A paused mapping still materializes when asked to.
    run = _run(tool, {"action": "materialize_table_mapping", "mapping_id": str(mapping_id)})
    assert "error" not in run, run
    assert run["status"] == "queued"

    resumed = _run(tool, {"action": "resume_table_mapping", "mapping_id": str(mapping_id)})

    assert "error" not in resumed, resumed
    assert resumed["automatic_refresh_paused"] is False
    db_session.refresh(row)
    assert row.automatic_refresh_paused_at is None
