"""Snapshot state schema validation (log-only path).

Validation is intentionally permissive today — every workspace's
:class:`WorkspaceModule.state_schema` extends ``_PermissiveBase`` with
``extra="allow"``. The macro test in ``test_workspace_module_contract.py``
already verifies the schemas exist and instantiate. These tests cover
the API-side validator: it must log on shape errors, never block the
write, and route through the workspace module registry.

Once a workspace's schema is tightened to ``extra="forbid"`` (or adds
required fields), this file gains per-workspace cases asserting the
warning is emitted for known-bad payloads.
"""

from __future__ import annotations

import logging

import pytest

from backend.api.workspaces.snapshots import _validate_state_against_schema

pytestmark = pytest.mark.unit


class TestStateValidation:
    def test_unknown_kind_is_silently_ignored(self, caplog: pytest.LogCaptureFixture) -> None:
        # If a snapshot somehow reaches this validator with a kind that
        # has no workspace module (e.g. legacy ``"document"`` chat seed),
        # validation must not raise — the kind is filtered upstream.
        with caplog.at_level(logging.WARNING):
            _validate_state_against_schema("not-a-real-kind", {"foo": "bar"})
        warnings = [r for r in caplog.records if r.levelno >= logging.WARNING]
        assert warnings == []

    def test_permissive_state_passes_silently(self, caplog: pytest.LogCaptureFixture) -> None:
        # Today's schemas are extra="allow"; any dict shape passes.
        with caplog.at_level(logging.WARNING):
            _validate_state_against_schema(
                "document_workspace",
                {
                    "workspace_id": "abc",
                    "active_tab": "documents",
                    "anything_else": [1, 2, 3],
                },
            )
        warnings = [r for r in caplog.records if r.levelno >= logging.WARNING]
        assert warnings == []

    def test_non_dict_state_logs_warning_but_does_not_raise(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        # Pydantic refuses to validate a non-dict against a model. The
        # validator must catch and warn rather than 5xx the request —
        # losing a snapshot breaks back-arrow nav, which is worse than
        # a slightly-malformed entry surviving.
        with caplog.at_level(logging.WARNING):
            _validate_state_against_schema("document_workspace", "not-a-dict")  # type: ignore[arg-type]
        warnings = [
            r
            for r in caplog.records
            if r.levelno >= logging.WARNING and "schema validation" in r.getMessage()
        ]
        assert len(warnings) == 1
