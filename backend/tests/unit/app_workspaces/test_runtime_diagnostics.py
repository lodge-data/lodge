"""Runtime reports are browser-supplied, so every field is bounded on write."""

from __future__ import annotations

import json
import uuid

import pytest

from backend.core.agent.app_workspace import diagnostics as app_workspace_diagnostics
from backend.modules.app_workspaces.output_truncation import (
    bounded_output,
    truncate_middle,
)
from backend.modules.app_workspaces.runtime_diagnostics import (
    MAX_CONSOLE_ENTRIES,
    normalize_report,
    read_report,
    store_report,
    wait_for_report,
)


def test_normalizes_and_bounds_a_hostile_report() -> None:
    report = normalize_report(
        {
            "build_status": "ready" * 100,
            "console": [{"level": "explode", "text": "x" * 50_000}] * 5_000,
            "runtime_errors": ["boom"] * 5_000,
            "rendered": {
                "element_count": 12,
                "unstyled_count": 9,
                "elements": [{"tag": "div", "classes": "a", "styled": False}] * 5_000,
            },
            "embedded_networks": [
                {
                    "id": "network-main",
                    "workspaceId": "workspace-1",
                    "graphCount": 2,
                    "views": ["relational", "geographic"],
                    "rect": {"x": 4, "y": 8, "width": 900, "height": 500},
                }
            ]
            * 100,
            "screenshot": "javascript:alert(1)",
        }
    )

    assert report["revision"] is None, "the client must not assert its own freshness"
    assert len(report["build_status"]) <= 40
    assert len(report["console"]) == MAX_CONSOLE_ENTRIES
    assert report["console"][0]["level"] == "log", "an unknown level must not pass through"
    assert len(report["console"][0]["text"]) <= 2_000
    assert len(report["rendered"]["elements"]) <= 200
    assert len(report["embedded_networks"]) == 8
    assert report["embedded_networks"][0]["graph_count"] == 2
    assert report["screenshot"] is None, "only data:image URLs may reach the model"


def test_accepts_a_real_screenshot() -> None:
    report = normalize_report({"screenshot": "data:image/png;base64,AAAA"})

    assert report["screenshot"] == "data:image/png;base64,AAAA"


def test_missing_fields_do_not_raise() -> None:
    report = normalize_report({})

    assert report["console"] == []
    assert report["rendered"] is None
    assert report["screenshot"] is None


def test_truncation_keeps_the_tail_where_failures_are() -> None:
    text = "\n".join(f"line {index}" for index in range(2_000))

    result = truncate_middle(text, 400)

    assert len(result) <= 500
    assert "line 0" in result, "the head must survive"
    assert "line 1999" in result, "the tail is where the failure is"
    assert "characters omitted" in result


def test_bounded_output_states_the_original_size() -> None:
    text = "x" * 10_000

    result = bounded_output(text, 500)

    assert result.startswith("Warning: truncated output (original token count: 2500)")
    assert "Total output lines: 1" in result


def test_short_output_is_returned_untouched() -> None:
    assert bounded_output("all good", 500) == "all good"


def test_revision_is_stamped_by_the_server_not_the_payload() -> None:
    """Freshness gates whether a report is trusted and whether its screenshot
    reaches the model, so a caller must never be able to assert it."""

    report = normalize_report({"revision": 999}, revision=7)

    assert report["revision"] == 7


def test_exact_revision_report_survives_a_late_stale_write(monkeypatch) -> None:
    class FakeRedis:
        def __init__(self) -> None:
            self.values: dict[str, str] = {}

        def set(self, key: str, value: str, *, ex: int) -> None:
            self.values[key] = value

        def get(self, key: str) -> str | None:
            return self.values.get(key)

        def eval(
            self,
            _script: str,
            _key_count: int,
            key: str,
            encoded: str,
            revision: str,
            _ttl: str,
        ) -> int:
            current = self.values.get(key)
            if current and json.loads(current)["revision"] > int(revision):
                return 0
            self.values[key] = encoded
            return 1

    client = FakeRedis()
    monkeypatch.setattr(
        "backend.modules.app_workspaces.runtime_diagnostics.redis_client.get_redis",
        lambda: client,
    )
    workspace_id = uuid.uuid4()

    store_report(workspace_id, {"build_status": "old"}, revision=41)
    store_report(workspace_id, {"build_status": "current"}, revision=46)
    store_report(workspace_id, {"build_status": "late-old"}, revision=41)

    assert read_report(workspace_id)["revision"] == 46
    assert read_report(workspace_id)["build_status"] == "current"


def test_wait_for_report_requires_the_exact_revision(monkeypatch) -> None:
    reports = iter([{"revision": 6}, {"revision": 7}])
    monkeypatch.setattr(
        "backend.modules.app_workspaces.runtime_diagnostics.read_report",
        lambda _workspace_id, **_options: next(reports),
    )
    monkeypatch.setattr(
        "backend.modules.app_workspaces.runtime_diagnostics.time.sleep",
        lambda _seconds: None,
    )

    report = wait_for_report(uuid.uuid4(), revision=7, timeout_seconds=1)

    assert report == {"revision": 7}


def test_stale_runtime_details_are_withheld_from_agent_diagnostics(monkeypatch) -> None:
    workspace = type(
        "Workspace",
        (),
        {
            "id": uuid.uuid4(),
            "project_id": uuid.uuid4(),
            "revision": 34,
            "source_files": {"src/main.tsx": "export {};"},
            "dependencies": {"react": "19.2.5", "react-dom": "19.2.5"},
        },
    )()
    monkeypatch.setattr(
        app_workspace_diagnostics,
        "read_report",
        lambda _workspace_id: {
            "revision": 28,
            "console": [{"level": "log", "text": "0 approvals"}],
            "rendered": {"body_text_sample": "0 entities"},
            "screenshot": "data:image/png;base64,AAAA",
        },
    )

    diagnostics = app_workspace_diagnostics.full_diagnostics(workspace)

    assert diagnostics["runtime"]["state"] == "stale"
    assert diagnostics["runtime"]["reported_revision"] == 28
    assert "console" not in diagnostics["runtime"]
    assert "rendered" not in diagnostics["runtime"]
    assert "0 entities" not in str(diagnostics)
    assert "_vision_image" not in diagnostics


def test_keeps_the_count_of_data_requests_still_out() -> None:
    def pending(value: object) -> object:
        return normalize_report({"rendered": {"data_requests_pending": value}})["rendered"][
            "data_requests_pending"
        ]

    assert pending(2) == 2
    assert pending(0) == 0
    assert pending(-1) is None
    assert pending(True) is None, "a flag is not a count"
    assert pending("3") is None


def _current_report_workspace(monkeypatch, rendered: dict) -> object:
    workspace = type(
        "Workspace",
        (),
        {
            "id": uuid.uuid4(),
            "project_id": uuid.uuid4(),
            "revision": 7,
            "source_files": {"src/main.tsx": "export {};"},
            "dependencies": {"react": "19.2.5", "react-dom": "19.2.5"},
        },
    )()
    monkeypatch.setattr(
        app_workspace_diagnostics,
        "read_report",
        lambda _workspace_id: {"revision": 7, "console": [], "rendered": rendered},
    )
    return workspace


@pytest.mark.parametrize(("pending", "noted"), [(2, True), (0, False)])
def test_agent_is_told_when_a_snapshot_caught_the_app_waiting_on_data(
    monkeypatch, pending: int, noted: bool
) -> None:
    workspace = _current_report_workspace(
        monkeypatch,
        {"body_text_sample": "Reading linked records…", "data_requests_pending": pending},
    )

    rendered = app_workspace_diagnostics.full_diagnostics(workspace)["runtime"]["rendered"]

    assert ("data_requests_note" in rendered) is noted
    if noted:
        assert "2 Lodge data request(s) still unanswered" in rendered["data_requests_note"]
