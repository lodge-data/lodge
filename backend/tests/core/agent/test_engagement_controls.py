"""Engagement control tests: the agent's data-to-deliverable plan driver.

Pins the durable-plan contract: one active plan per project, append-only
stage notes across sessions, idempotent gate parking, the completion
guard (no quiet give-ups), and admin-only access.
"""

from __future__ import annotations

import pytest
from sqlmodel import Session

from backend.core.agent.workspace_build.engagement_controls import run_engagement_control
from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.modules.agent_engagements.playbook import ENGAGEMENT_STAGES, PLAYBOOK_VERSION
from backend.tests.core.agent.workspace_build_tool_test_helpers import auth_user

pytestmark = pytest.mark.integration


def _run(session_factory, project: Project, admin_user: User, payload: dict) -> dict:
    return run_engagement_control(
        session_factory=session_factory,
        project_id=project.id,
        auth_user=auth_user(admin_user),
        tool_input={"payload": payload},
    )


def _start(session_factory, project: Project, admin_user: User) -> dict:
    result = _run(
        session_factory,
        project,
        admin_user,
        {
            "action": "start_engagement",
            "name": "Parish outreach engagement",
            "goal": "Parish directory data to a governed outreach email deliverable.",
        },
    )
    assert "error" not in result, result
    return result


def test_start_engagement_seeds_playbook_stages(
    session_factory, db_session: Session, project: Project, admin_user: User
) -> None:
    result = _start(session_factory, project, admin_user)
    engagement = result["engagement"]
    assert engagement["status"] == "active"
    assert engagement["playbook_version"] == PLAYBOOK_VERSION
    assert [stage["key"] for stage in engagement["stages"]] == [key for key, _ in ENGAGEMENT_STAGES]
    assert all(stage["status"] == "pending" for stage in engagement["stages"])
    assert engagement["current_stage"] == "intake"
    assert engagement["open_gate_count"] == 0


def test_one_active_engagement_per_project(
    session_factory, db_session: Session, project: Project, admin_user: User
) -> None:
    _start(session_factory, project, admin_user)
    second = _run(
        session_factory,
        project,
        admin_user,
        {"action": "start_engagement", "name": "Another", "goal": "Fork the journey."},
    )
    assert "error" in second
    assert "active engagement already exists" in second["error"]


def test_get_playbook_serves_full_sop(
    session_factory, db_session: Session, project: Project, admin_user: User
) -> None:
    result = _run(session_factory, project, admin_user, {"action": "get_playbook"})
    assert result["playbook_version"] == PLAYBOOK_VERSION
    # The operating rules the whole feature exists to enforce.
    assert "Drive until blocked; never through a gate" in result["playbook"]
    assert "Verify before advancing" in result["playbook"]
    for key, _title in ENGAGEMENT_STAGES:
        assert key in result["playbook"], f"playbook must document stage {key}"


def test_get_playbook_uses_source_aware_resolution_policy(
    session_factory, db_session: Session, project: Project, admin_user: User
) -> None:
    result = _run(session_factory, project, admin_user, {"action": "get_playbook"})
    instructions = " ".join(result["playbook"].split())
    for requirement in (
        "Before writing world entities from each source",
        "Reuse compatible saved contracts",
        "M2 retrieves candidates; M3 adjudicates categorical outcomes",
        "A profile label does not enable a scorer",
        "only if configured and authorized",
        "auto-merge disabled until approval supports it",
        "Do not equate a merge-free pass with complete coverage",
        "any remaining review or coverage gap",
    ):
        assert requirement in instructions
    assert "run resolution TO FIXPOINT" not in instructions


def test_stage_notes_append_across_sessions(
    session_factory, db_session: Session, project: Project, admin_user: User
) -> None:
    _start(session_factory, project, admin_user)
    first = _run(
        session_factory,
        project,
        admin_user,
        {
            "action": "update_stage",
            "stage_key": "import_data",
            "status": "in_progress",
            "notes": "Connected parish directory: 1314 documents.",
        },
    )
    assert "error" not in first, first
    second = _run(
        session_factory,
        project,
        admin_user,
        {
            "action": "update_stage",
            "stage_key": "import_data",
            "status": "done",
            "notes": "Verified counts: 1314 docs, 133 files.",
        },
    )
    stage = next(stage for stage in second["engagement"]["stages"] if stage["key"] == "import_data")
    # Both sessions' verification records survive - append, not overwrite.
    assert "1314 documents" in stage["notes"]
    assert "Verified counts" in stage["notes"]
    assert stage["status"] == "done"


def test_unknown_stage_key_fails_loud(
    session_factory, db_session: Session, project: Project, admin_user: User
) -> None:
    _start(session_factory, project, admin_user)
    result = _run(
        session_factory,
        project,
        admin_user,
        {"action": "update_stage", "stage_key": "not_a_stage", "status": "done"},
    )
    assert "error" in result and "unknown stage" in result["error"]


def test_park_gate_is_idempotent_and_counts_open(
    session_factory, db_session: Session, project: Project, admin_user: User
) -> None:
    _start(session_factory, project, admin_user)
    payload = {
        "action": "park_gate",
        "gate_key": "approve-campaign-task",
        "title": "Approve the campaign agent task",
        "gate_kind": "branch_merge",
        "detail": "Open the agent step in the automation inspector and approve.",
    }
    first = _run(session_factory, project, admin_user, payload)
    assert first["engagement"]["open_gate_count"] == 1
    # Re-parking from a resumed session refreshes, never duplicates.
    second = _run(session_factory, project, admin_user, payload)
    assert second["engagement"]["open_gate_count"] == 1
    assert len(second["engagement"]["gates"]) == 1

    cleared = _run(
        session_factory,
        project,
        admin_user,
        {"action": "clear_gate", "gate_key": "approve-campaign-task"},
    )
    assert cleared["engagement"]["open_gate_count"] == 0
    assert cleared["engagement"]["gates"][0]["status"] == "cleared"


def test_complete_requires_all_stages_resolved(
    session_factory, db_session: Session, project: Project, admin_user: User
) -> None:
    _start(session_factory, project, admin_user)
    blocked = _run(session_factory, project, admin_user, {"action": "complete_engagement"})
    assert "error" in blocked and "cannot complete" in blocked["error"]

    for key, _title in ENGAGEMENT_STAGES:
        result = _run(
            session_factory,
            project,
            admin_user,
            {
                "action": "update_stage",
                "stage_key": key,
                "status": "done",
                "notes": "verified",
            },
        )
        assert "error" not in result, result
    completed = _run(session_factory, project, admin_user, {"action": "complete_engagement"})
    assert completed["engagement"]["status"] == "completed"

    # With the plan completed, a new engagement may start.
    again = _start(session_factory, project, admin_user)
    assert again["engagement"]["status"] == "active"


def test_skipped_with_reason_counts_as_resolved(
    session_factory, db_session: Session, project: Project, admin_user: User
) -> None:
    _start(session_factory, project, admin_user)
    for key, _title in ENGAGEMENT_STAGES:
        status = "skipped" if key == "keepup_automation" else "done"
        _run(
            session_factory,
            project,
            admin_user,
            {
                "action": "update_stage",
                "stage_key": key,
                "status": status,
                "notes": "one-shot engagement" if status == "skipped" else "verified",
            },
        )
    completed = _run(session_factory, project, admin_user, {"action": "complete_engagement"})
    assert completed["engagement"]["status"] == "completed"


def test_requires_admin(
    session_factory, db_session: Session, project: Project, admin_user: User
) -> None:
    anonymous = run_engagement_control(
        session_factory=session_factory,
        project_id=project.id,
        auth_user=None,
        tool_input={"payload": {"action": "get_engagement"}},
    )
    assert "error" in anonymous and "admin" in anonymous["error"]
