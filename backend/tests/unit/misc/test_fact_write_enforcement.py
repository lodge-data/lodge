"""Tests for :mod:`backend.core.agent._fact_write_enforcement`.

Covers the harness-level gate: a structured warning
fires when a fact-producing tool action runs without ``asset_refs``,
and stays silent otherwise.
"""

from __future__ import annotations

import logging

import pytest

from backend.core.agent._fact_write_enforcement import (
    FACT_PRODUCING_ACTIONS,
    warn_if_missing_asset_refs,
)

pytestmark = pytest.mark.unit


def _fact_warnings(records: list[logging.LogRecord]) -> list[logging.LogRecord]:
    """Filter caplog records to ones the harness emitted.

    Matches on the static log message so test assertions don't
    depend on incidental WARNING records from other modules.
    """
    return [r for r in records if r.message == "fact-producing tool action ran without asset_refs"]


class TestRegistry:
    def test_known_fact_producing_actions(self) -> None:
        """The registry lists fact-producing actions that need citations."""
        pairs = {(entry.tool_name, entry.action) for entry in FACT_PRODUCING_ACTIONS}
        assert pairs == {
            ("control_document_workspace", "append_text"),
            ("control_document_workspace", "replace_text"),
            ("control_document_workspace", "replace_text_at"),
            ("control_spreadsheet_workspace", "write_cells"),
            ("control_spreadsheet_workspace", "write_range"),
            ("control_spreadsheet_workspace", "set_formulas"),
        }

    def test_every_entry_has_a_human_hint(self) -> None:
        """The hint is what an operator reads when chasing a regression
        — it must be present and non-empty."""
        for entry in FACT_PRODUCING_ACTIONS:
            assert entry.hint.strip(), f"{entry.tool_name}.{entry.action} missing hint"


class TestWarningFires:
    def test_append_text_without_asset_refs_warns(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.WARNING, logger="backend.core.agent._fact_write_enforcement"):
            warn_if_missing_asset_refs(
                "control_document_workspace",
                {"action": "append_text", "text": "x"},
                iteration=3,
            )
        warnings = _fact_warnings(caplog.records)
        assert len(warnings) == 1
        record = warnings[0]
        assert record.tool == "control_document_workspace"  # type: ignore[attr-defined]
        assert record.action == "append_text"  # type: ignore[attr-defined]
        assert record.iteration == 3  # type: ignore[attr-defined]
        # The hint text should be carried through so log shippers
        # can show operators what was expected.
        assert "asset_refs" in record.expected  # type: ignore[attr-defined]

    def test_empty_asset_refs_list_counts_as_missing(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """An empty list would emit zero citation edges anyway —
        same observability signal as the omitted case."""
        with caplog.at_level(logging.WARNING, logger="backend.core.agent._fact_write_enforcement"):
            warn_if_missing_asset_refs(
                "control_spreadsheet_workspace",
                {"action": "write_cells", "input": {}, "asset_refs": []},
            )
        assert len(_fact_warnings(caplog.records)) == 1

    def test_non_list_asset_refs_counts_as_missing(self, caplog: pytest.LogCaptureFixture) -> None:
        """A typo (object instead of list) bypasses the parser too —
        the gate flags it the same way."""
        with caplog.at_level(logging.WARNING, logger="backend.core.agent._fact_write_enforcement"):
            warn_if_missing_asset_refs(
                "control_document_workspace",
                {"action": "replace_text", "text": "x", "asset_refs": "oops"},
            )
        assert len(_fact_warnings(caplog.records)) == 1


class TestWarningStaysSilent:
    def test_action_with_asset_refs_does_not_warn(self, caplog: pytest.LogCaptureFixture) -> None:
        with caplog.at_level(logging.WARNING, logger="backend.core.agent._fact_write_enforcement"):
            warn_if_missing_asset_refs(
                "control_document_workspace",
                {
                    "action": "append_text",
                    "asset_refs": [
                        {
                            "kind": "document",
                            "id": "00000000-0000-0000-0000-000000000001",
                        }
                    ],
                },
            )
        assert _fact_warnings(caplog.records) == []

    def test_document_and_spreadsheet_fact_writes_warn_without_asset_refs(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.WARNING, logger="backend.core.agent._fact_write_enforcement"):
            warn_if_missing_asset_refs(
                "control_document_workspace",
                {"action": "append_text", "text": "Revenue increased."},
            )
            warn_if_missing_asset_refs(
                "control_spreadsheet_workspace",
                {"action": "set_formulas", "input": {"range": "B2:B10"}},
            )
        records = _fact_warnings(caplog.records)
        assert [record.tool for record in records] == [  # type: ignore[attr-defined]
            "control_document_workspace",
            "control_spreadsheet_workspace",
        ]

    def test_unrelated_action_on_same_tool_does_not_warn(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """``append_text`` is fact-producing; ``rename`` on the
        same tool is structural-only and must not trigger the gate."""
        with caplog.at_level(logging.WARNING, logger="backend.core.agent._fact_write_enforcement"):
            warn_if_missing_asset_refs(
                "control_document_workspace",
                {"action": "rename", "name": "x"},
            )
        assert _fact_warnings(caplog.records) == []

    def test_unknown_tool_does_not_warn(self, caplog: pytest.LogCaptureFixture) -> None:
        with caplog.at_level(logging.WARNING, logger="backend.core.agent._fact_write_enforcement"):
            warn_if_missing_asset_refs(
                "search_documents",
                {"query": "anything"},
            )
        assert _fact_warnings(caplog.records) == []

    def test_empty_tool_input_does_not_crash_or_warn(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Malformed LLM calls land in the dispatcher with ``{}`` —
        the gate must not blow up on the empty dict."""
        with caplog.at_level(logging.WARNING, logger="backend.core.agent._fact_write_enforcement"):
            warn_if_missing_asset_refs("control_document_workspace", {})
        assert _fact_warnings(caplog.records) == []

    def test_unhashable_action_does_not_crash(self, caplog: pytest.LogCaptureFixture) -> None:
        """``action`` flows from LLM JSON; a list/dict value would be
        unhashable as a dict key. The gate must coerce non-string
        values to ``None`` so ``_INDEX.get`` can't raise out of an
        observability hook and crash the tool-exec loop."""
        with caplog.at_level(logging.WARNING, logger="backend.core.agent._fact_write_enforcement"):
            warn_if_missing_asset_refs(
                "control_document_workspace",
                {"action": ["append_text"], "text": "x"},
            )
        # No registry entry for ``(control_document_workspace, None)`` and
        # ``action`` was coerced to None, so no warning fires — but
        # critically, no TypeError either.
        assert _fact_warnings(caplog.records) == []

    def test_long_action_truncated_in_log(
        self, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Defensive guard: if a future ``(tool, None)`` registry
        entry routes an LLM-controlled ``action`` value into the log,
        oversize values are truncated so log shippers can't be DOSed.

        Simulated by injecting a temporary ``(tool, None)`` entry so
        the unkeyed-fallback lookup fires and the unbounded ``action``
        value reaches the log record.
        """
        import backend.core.agent._fact_write_enforcement as mod

        fake_entry = mod.FactProducingAction(
            tool_name="fake_unkeyed_tool", action=None, hint="testing only"
        )
        monkeypatch.setitem(mod._INDEX, ("fake_unkeyed_tool", None), fake_entry)

        long_action = "x" * 5000
        with caplog.at_level(logging.WARNING, logger="backend.core.agent._fact_write_enforcement"):
            warn_if_missing_asset_refs("fake_unkeyed_tool", {"action": long_action})
        warnings = _fact_warnings(caplog.records)
        assert len(warnings) == 1
        logged_action: str = warnings[0].action  # type: ignore[attr-defined]
        # 128-byte cap (see ``_MAX_ACTION_LOG_LEN``) plus the "..." marker.
        assert len(logged_action) < 200
        assert logged_action.endswith("...")
