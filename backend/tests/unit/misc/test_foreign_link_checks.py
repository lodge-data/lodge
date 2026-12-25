"""Merge readiness must retain every unresolved cross-project target."""

from types import SimpleNamespace
from uuid import uuid4

from backend.modules.project_branches import foreign_link_checks


def test_merge_readiness_returns_every_unresolved_target(monkeypatch):
    problems = [
        {
            "relationship_id": str(uuid4()),
            "relationship_type": "plays_for",
            "entity_id": str(uuid4()),
            "project_id": str(uuid4()),
            "project_name": "Teams",
            "state": "tombstoned",
            "reason": "deleted",
        }
        for _ in range(201)
    ]
    monkeypatch.setattr(
        foreign_link_checks, "unresolved_foreign_targets", lambda _session, _branch: problems
    )

    result = foreign_link_checks.foreign_link_targets_check(None, SimpleNamespace(id=uuid4()))

    assert result["count"] == len(problems)
    assert result["targets"] == problems


def test_persisted_readiness_omits_foreign_target_details(monkeypatch):
    secret = "private project and record"
    problems = [
        {
            "relationship_id": secret,
            "relationship_type": "plays_for",
            "entity_id": secret,
            "project_id": secret,
            "project_name": secret,
            "state": "tombstoned",
            "reason": secret,
        }
    ]
    monkeypatch.setattr(
        foreign_link_checks, "unresolved_foreign_targets", lambda _session, _branch: problems
    )

    result = foreign_link_checks.foreign_link_targets_check(
        None, SimpleNamespace(id=uuid4()), include_details=False
    )

    assert result["count"] == 1
    assert "targets" not in result
    assert secret not in str(result)
