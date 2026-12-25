"""A computed value whose input is later merged into another record.

A merge leaves the merged-away row in place, so edits after it land on the
survivor. The staleness read compares the run's fingerprints with the survivor
and names the survivor, never the merged-away row.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.tests.integration.misc.test_computed_value_staleness import (
    _computed,
    _evaluate_operation,
    _run,
    _stub_function,
)
from backend.tests.integration.access.test_revision_fold_access import _merge

pytestmark = pytest.mark.integration


def test_an_input_merged_after_the_run_is_compared_with_its_survivor(
    client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    study, parameter, operation = _evaluate_operation(db_session, project, admin_user)
    _stub_function(monkeypatch, "80 Ah")
    _run(db_session, operation, study, admin_user, scenario="baseline")

    keeper = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type=parameter.entity_type,
        canonical_name="Wheel radius (spec sheet)",
        aliases=["Wheel radius (spec sheet)"],
        properties=dict(parameter.properties or {}),
        mention_count=1,
        source_documents=[],
        context_summary="Wheel radius",
    )
    db_session.add(keeper)
    db_session.flush()
    _merge(db_session, project, keeper, parameter)
    db_session.commit()

    # The survivor holds the value the run read, so nothing changed.
    fresh = _computed(client, admin_user, project, study.id)["recommended_option"]
    assert fresh["stale"] is False, fresh["changed_inputs"]

    # An edit after the merge lands on the survivor and makes the value stale.
    db_session.refresh(keeper)
    keeper.properties = {**keeper.properties, "value": 0.2}
    db_session.add(keeper)
    db_session.commit()
    stale = _computed(client, admin_user, project, study.id)["recommended_option"]
    assert stale["stale"] is True
    assert stale["changed_inputs"] == [
        {
            "entity_id": str(keeper.id),
            "entity_name": "Wheel radius (spec sheet)",
            "entity_type": parameter.entity_type,
            "change": "properties_changed",
            "properties": ["value"],
            "restricted_property_count": 0,
            "changed_at": stale["changed_inputs"][0]["changed_at"],
        }
    ]
