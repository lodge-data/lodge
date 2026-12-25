from __future__ import annotations

from unittest.mock import MagicMock

from backend.core.ops.tasks.ontology import engineering_verification_refresh


def test_scheduled_refresh_logs_only_actionable_ticks(monkeypatch) -> None:
    session = MagicMock()
    log = MagicMock()
    monkeypatch.setattr(
        engineering_verification_refresh,
        "active_project_branch_scopes",
        lambda _session: iter([None]),
    )
    monkeypatch.setattr(engineering_verification_refresh, "logger", log)
    monkeypatch.setattr(
        engineering_verification_refresh,
        "refresh_due_engineering_verifications",
        lambda _session: {"checked": 1, "changed": 0, "events": 0, "malformed": 0},
    )

    engineering_verification_refresh.run_scheduled_engineering_verification_refresh(session)

    log.info.assert_not_called()
    monkeypatch.setattr(
        engineering_verification_refresh,
        "refresh_due_engineering_verifications",
        lambda _session: {"checked": 1, "changed": 1, "events": 1, "malformed": 0},
    )

    engineering_verification_refresh.run_scheduled_engineering_verification_refresh(session)

    log.info.assert_called_once()
