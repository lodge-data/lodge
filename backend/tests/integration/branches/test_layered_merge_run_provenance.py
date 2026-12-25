"""A Main rematerialization that only restamps run provenance does not block a merge.

A materialization rerun on Main rewrites every row it projects with identical
content and a new ``projection_run_id`` / ``source_materialization_id`` /
``output_locator``. A branch forked before the rerun still edits the same Main
state, so readiness and the flip must let it merge, and Main must keep the
newer stamp the branch never touched. A real content change on Main after the
fork still blocks it.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Any

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.projects.projects import Project
from backend.modules.project_branches.foreign_target_triggers import (
    install_foreign_target_triggers,
)
from backend.modules.project_branches.merge_layered_plan import STAGES
from backend.tests.support.layered_merge_fixture import (
    LayeredMergeFixture,
    build_layered_merge_fixture,
    claim_merge,
    run_merge,
)
from backend.tests.support.owner_privileges import schema_owner

pytestmark = pytest.mark.integration

ENTITY_LOCATOR = {"properties": ["tier"]}


@pytest.fixture
def fixture(db_session: Session, project: Project) -> LayeredMergeFixture:
    with schema_owner(db_session):
        install_foreign_target_triggers(db_session)
    return build_layered_merge_fixture(db_session, project)


def _named(fixture: LayeredMergeFixture, name: str) -> uuid.UUID:
    return next(row_id for row_id, label in fixture.labels.items() if label == name)


def _main_rerun(db_session: Session, project: Project) -> uuid.UUID:
    run = OntologyProjectionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        status="completed",
        started_at=datetime.now(timezone.utc),
        source_asset_kind="datatable",
        source_asset_id=uuid.uuid4(),
        projector_id="tabular-relationships:rerun",
        write_scope="rerun",
        metadata_json={},
        stage_statuses={},
    )
    db_session.add(run)
    db_session.commit()
    return run.id


def _restamp(db_session: Session, fixture: LayeredMergeFixture, run_id: uuid.UUID) -> None:
    """What the rerun writes over the two Main rows the branch edits."""

    for table, name, locator in (
        ("entities", "edit", ENTITY_LOCATOR),
        ("entity_relationships", "main_partner", None),
    ):
        db_session.execute(
            text(
                f"UPDATE {table} SET projection_run_id = :run, output_locator = "
                "CAST(:locator AS jsonb), updated_at = now() WHERE id = :id"
            ),
            {"run": run_id, "locator": json.dumps(locator), "id": _named(fixture, name)},
        )
    db_session.commit()


def _check(report: dict[str, Any], name: str) -> dict[str, Any] | None:
    checks = (report.get("checks") or {}).get("checks") or []
    return next((check for check in checks if check["name"] == name), None)


def _assert_merged_with_main_stamp(
    db_session: Session, fixture: LayeredMergeFixture, run_id: uuid.UUID
) -> None:
    db_session.expire_all()
    edit = db_session.get(Entity, _named(fixture, "edit"))
    assert edit is not None and edit.project_branch_id is None
    assert edit.properties == {"tier": "gold"}
    assert edit.projection_run_id == run_id
    assert edit.output_locator == ENTITY_LOCATOR
    partner = db_session.get(EntityRelationship, _named(fixture, "main_partner"))
    assert partner is not None and partner.project_branch_id is None
    assert partner.properties == {"since": "2024"}
    assert partner.projection_run_id == run_id


def test_a_provenance_only_rerun_after_the_fork_merges_and_keeps_mains_stamp(
    db_session: Session, project: Project, fixture: LayeredMergeFixture
) -> None:
    run_id = _main_rerun(db_session, project)
    _restamp(db_session, fixture, run_id)

    report = run_merge(db_session, fixture)

    diverged = _check(report, "main_has_not_diverged")
    assert diverged is None or diverged["status"] == "passed", diverged
    assert "flip_recheck" not in report
    _assert_merged_with_main_stamp(db_session, fixture, run_id)


def test_a_provenance_only_rerun_after_readiness_does_not_fail_the_flip(
    db_session: Session, project: Project, fixture: LayeredMergeFixture
) -> None:
    run_id = _main_rerun(db_session, project)
    run = claim_merge(db_session, fixture)
    restamped = False

    def checkpoint() -> None:
        nonlocal restamped
        db_session.refresh(run)
        layered = (run.report or {}).get("layered")
        if not restamped and layered and len(layered["done"]) == len(STAGES):
            _restamp(db_session, fixture, run_id)
            restamped = True

    report = run_merge(db_session, fixture, run=run, checkpoint=checkpoint)

    assert restamped
    assert "flip_recheck" not in report
    _assert_merged_with_main_stamp(db_session, fixture, run_id)


def test_a_content_change_on_main_after_the_fork_still_blocks_the_merge(
    db_session: Session, project: Project, fixture: LayeredMergeFixture
) -> None:
    run_id = _main_rerun(db_session, project)
    _restamp(db_session, fixture, run_id)
    db_session.execute(
        text(
            "UPDATE entity_relationships SET properties = CAST(:properties AS jsonb) WHERE id = :id"
        ),
        {"properties": json.dumps({"since": "1999"}), "id": _named(fixture, "main_partner")},
    )
    db_session.commit()
    run = claim_merge(db_session, fixture)

    with pytest.raises(ValueError, match="main_has_not_diverged"):
        run_merge(db_session, fixture, run=run)

    db_session.rollback()
    db_session.refresh(run)
    diverged = _check(run.report or {}, "main_has_not_diverged")
    # The content change blocks; the restamped-only entity edit does not.
    assert diverged is not None and diverged["status"] == "failed"
    assert diverged["count"] == 1
    assert diverged["examples"] == ["main_partner"]
    partner = db_session.get(EntityRelationship, _named(fixture, "main_partner"))
    assert partner is not None and partner.properties == {"since": "1999"}
