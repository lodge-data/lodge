"""Every real merge verifies itself: Main after the flip against the branch before it.

The season scenario is merged through the worker path, which runs the
post-merge verification (``merge_verification``). A clean merge records
``verified`` on the run; a merge with a flip bug (the remap of references from
working copies to their Main rows skipped) still succeeds, and its run records
the differences and dangling references an operator needs, with the stage
``completed_with_differences``. The result is served by the run and review
endpoints the branch UI reads.
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, col, select

from backend.models.project_branches import ProjectBranchMergeRun
from backend.tests.acceptance.branches import scenario as fixture_scenario


@pytest.fixture
def variant() -> dict[str, Any]:
    # Bundles target the Ducks working copy, so the flip has references to
    # remap, and a duplicate resolves into the edited Ducks (a dedup canonical).
    return {"edit_before_ingest": True, "dedup": "into_edited"}


def _run(session: Session, scenario: fixture_scenario.Scenario) -> ProjectBranchMergeRun:
    session.expire_all()
    runs = [
        run
        for run in session.exec(
            select(ProjectBranchMergeRun)
            .where(col(ProjectBranchMergeRun.branch_id) == scenario.branch.id)
            .where(col(ProjectBranchMergeRun.action) == "merge")
            .execution_options(include_all_project_branches=True)
        ).all()
    ]
    assert len(runs) == 1
    return runs[0]


def test_a_clean_merge_verifies(
    admin_client: TestClient, db_session: Session, merged: fixture_scenario.Scenario
) -> None:
    run = _run(db_session, merged)
    verification = run.report["verification"]
    assert verification["status"] == "verified", verification.get("differences") or verification
    assert run.status == "succeeded" and run.stage == "completed"
    assert verification["complete"] is True
    sample = verification["sample"]
    assert sample["compared"] == sample["entities"] > 0
    # Every weighted source found its entities in the scenario.
    assert all(sample["candidates"].values()), sample
    assert set(sample["candidates"]) == {
        "edited",
        "dedup_canonical",
        "bundle_relationships",
        "time_series",
    }
    assert {"edited", "bundle_relationships"} <= set(sample["by_reason"]), sample
    assert sample["datatables"] and sample["files"]
    surfaces = verification["surfaces"]
    for surface in (
        "detail",
        "listed",
        "members",
        "relationships",
        "timeseries",
        "search",
        "datatables",
        "files",
        "library_kinds",
        "library_entity_types",
    ):
        assert surfaces[surface]["compared"] > 0, surface
        assert surfaces[surface]["differences"] == 0, surface
    assert verification["references"]["problems"] == []
    assert verification["references"]["columns_checked"] > 0
    assert set(verification["seconds"]) >= {"sample", "branch_capture", "main_capture"}

    served = admin_client.get(f"/api/admin/pipelines/branch-runs/{run.id}")
    assert served.status_code == 200, served.text
    assert served.json()["verification"]["status"] == "verified"
    # The Changes pane reads the review's latest run.
    review = admin_client.get(f"/api/admin/pipelines/branches/{merged.branch.id}/changes")
    assert review.status_code == 200, review.text
    latest = review.json()["latest_run"]
    assert latest["id"] == str(run.id)
    assert latest["verification"]["status"] == "verified"
    assert latest["verification"]["compared_entities"] == sample["compared"]


def test_a_missing_remap_is_detected_and_reported(
    admin_client: TestClient,
    db_session: Session,
    branch_built: fixture_scenario.Scenario,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "backend.modules.project_branches.merge_layered_flip.remap_to_main_rows",
        lambda *_args, **_kwargs: None,
    )
    fixture_scenario.merge(admin_client, db_session, branch_built)
    run = _run(db_session, branch_built)
    verification = run.report["verification"]

    # The merge is not undone; the run says Main differs from the branch.
    assert run.status == "succeeded"
    assert run.stage == "completed_with_differences"
    assert verification["status"] == "differences"
    assert verification["references"]["problems"], verification["references"]
    assert verification["difference_count"] == len(verification["differences"]) > 0
    assert any("relationships" in line for line in verification["differences"]), verification[
        "differences"
    ]
    assert verification["surfaces"]["relationships"]["differences"] > 0
    # Records and property values are named, never repeated (branch.read reads them).
    assert not any("{" in line for line in verification["differences"])

    served = admin_client.get(f"/api/admin/pipelines/branch-runs/{run.id}").json()
    assert served["stage"] == "completed_with_differences"
    assert served["verification"]["status"] == "differences"
    assert served["verification"]["difference_count"] == verification["difference_count"]
