"""The repair CLI configures the control session that blob reads need outside the app."""

from __future__ import annotations

import sys

import pytest

import backend.scripts.repairs.repair_upsert_redelete_counts as script


def test_main_configures_the_control_session_before_planning(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []
    monkeypatch.setattr(script, "create_ontology_cli_engine", lambda: object())
    monkeypatch.setattr(
        script, "set_control_session_factory", lambda factory: calls.append("control")
    )

    class _Session:
        def __init__(self, engine: object) -> None:
            pass

        def __enter__(self) -> "_Session":
            return self

        def __exit__(self, *exc: object) -> None:
            return None

    monkeypatch.setattr(script, "Session", _Session)
    monkeypatch.setattr(script, "candidate_tables", lambda session: calls.append("plan") or [])
    monkeypatch.setattr(sys, "argv", ["repair"])
    script.main()
    assert calls == ["control", "plan"]
