"""The agent uses the app it built; a wrong step says so instead of doing nothing."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from backend.core.agent.app_workspace import diagnostics
from backend.core.agent.loop.vision import VISION_CAPTION_KEY, VISION_IMAGE_KEY
from backend.modules.app_workspaces.preview_steps import (
    MAX_STEPS,
    normalize_step_results,
    parse_steps,
)
from backend.modules.app_workspaces.runtime_diagnostics import normalize_report


def test_steps_are_kept_in_order_without_unknown_fields() -> None:
    raw = [
        {"do": "click", "on": "Rosters", "note": "x"},
        {"do": "type", "on": "Search", "text": ""},
        {"do": "press", "on": "Enter"},
    ]

    assert parse_steps(raw) == [
        {"do": "click", "on": "Rosters"},
        {"do": "type", "on": "Search", "text": ""},
        {"do": "press", "on": "Enter"},
    ]
    assert parse_steps(None) == []


@pytest.mark.parametrize(
    ("raw", "said"),
    [
        ("click Rosters", "at most"),
        ([{"do": "click", "on": "a"}] * (MAX_STEPS + 1), "at most"),
        ([{"do": "hover", "on": "a"}], "step 1: do must be one of"),
        ([{"do": "click", "on": "a"}, {"do": "click", "on": " "}], "step 2: on must name"),
        ([{"do": "choose", "on": "Season"}], "step 1: choose needs text"),
        ([{"do": "click", "on": 4}], "step 1: on must be text"),
    ],
)
def test_a_wrong_step_is_named(raw, said) -> None:
    with pytest.raises(ValueError, match=said):
        parse_steps(raw)


def test_what_the_browser_says_happened_is_bounded() -> None:
    results = normalize_step_results(
        [{"step": "s" * 9_000, "ok": "yes", "problem": "p" * 9_000}, "junk"] * 50
    )

    assert len(results) <= MAX_STEPS
    assert results[0]["ok"] is False, "only a real true means it worked"
    assert len(results[0]["step"]) <= 400
    assert len(results[0]["problem"]) <= 2_000
    assert normalize_step_results("junk") == []


def test_a_report_carries_the_steps_controls_and_pictures() -> None:
    report = normalize_report(
        {
            "steps": [{"step": "click: Rosters", "ok": True}],
            "rendered": {
                "element_count": 3,
                "controls": ["Rosters", "Map"],
                "images": {"shown": 4, "failed": 1, "failed_examples": ["Crew photo"]},
            },
        }
    )

    assert report["steps"] == [{"step": "click: Rosters", "ok": True}]
    assert report["rendered"]["controls"] == ["Rosters", "Map"]
    assert report["rendered"]["images"]["failed"] == 1


def test_a_map_in_the_app_is_shown_to_the_agent(monkeypatch) -> None:
    """An agent that cannot see its own map asks a person whether it has markers."""

    pane = {
        "id": "hometowns",
        "showing": {"nodeCount": 291, "loading": False, "mapMode": "points"},
        "text": "291 places",
        "picture": "data:image/jpeg;base64,BBBB",
    }
    report = normalize_report(
        {
            "screenshot": "data:image/png;base64,AAAA",
            "embedded_networks": [pane, {**pane, "picture": "javascript:1"}, pane],
        },
        revision=3,
    )
    monkeypatch.setattr(diagnostics, "read_report", lambda _id: report)
    workspace = SimpleNamespace(
        id="app", project_id="project", name="Rowing", revision=3, source_files={}, dependencies={}
    )

    seen = diagnostics.full_diagnostics(workspace)  # type: ignore[arg-type]

    first, second, third = seen["runtime"]["embedded_networks"]
    assert first["showing"]["node_count"] == 291
    assert first["showing"]["loading"] is False
    assert first["text"] == "291 places"
    assert "picture" not in first, "a picture is looked at, not read as text"
    assert seen[VISION_IMAGE_KEY] == ["data:image/png;base64,AAAA", "data:image/jpeg;base64,BBBB"]
    assert "Its own picture follows" in seen[VISION_CAPTION_KEY]
    assert (second["id"], third["id"]) == ("hometowns", "hometowns")
