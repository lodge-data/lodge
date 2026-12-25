"""A connector sync inside a branch must not stall on a guaranteed rejection.

Production symptom: an agent building a workflow in a branch synced five
KenPom connector nodes. Every HTTP request returned 200 and every source file
was reached, then all five nodes sat at ``retrying_transient_failure`` until
they were cancelled, with ``materialized: null`` and no durable output.

The cause was ours twice over. ``PipelineOps`` opens a legacy ``pipeline_runs``
row, and that table is Main-only with no project_branch_id column, so the write
is rejected inside any branch. The rejection is a policy decision that is
identical on every attempt, but it was classified ``UNKNOWN`` -- which is not
in TERMINAL_KINDS -- so the worker retried it five times and described itself
as recovering from a transient upstream fault the whole time. The agent read
that status, waited, retried, and reported the connector as the blocker.
"""

from __future__ import annotations

import uuid

import pytest

from backend.core.connectors.sources.base import Source
from backend.core.connectors.sources.errors import TERMINAL_KINDS, ConnectorErrorKind
from backend.core.ontology.branch_scope import (
    BranchScopeViolation,
    selected_branch_scope,
)
from backend.core.ops.runner import PipelineOps

pytestmark = pytest.mark.unit


def test_a_branch_scope_violation_is_terminal_not_transient() -> None:
    """Retrying a policy rejection cannot succeed and hides the real cause."""

    error = Source.categorize_error(
        BranchScopeViolation("branch write was rejected for Main-only pipeline_runs")
    )

    assert error.is_terminal is True
    assert error.kind in TERMINAL_KINDS
    # The operator-facing message has to name the actual rejection rather than
    # an invented upstream fault.
    assert "Main-only pipeline_runs" in error.message


def test_an_unrecognised_error_is_still_treated_as_transient() -> None:
    """The terminal carve-out is for policy rejections only."""

    error = Source.categorize_error(TimeoutError("upstream slow"))

    assert error.is_terminal is False
    assert error.kind == ConnectorErrorKind.UNKNOWN.value


def test_pipeline_ops_skips_the_main_only_run_row_inside_a_branch() -> None:
    """In branch scope the legacy row is skipped, not attempted and rejected."""

    def _fail_if_used():  # pragma: no cover - must never be called
        raise AssertionError("no session should be opened inside a branch")

    with selected_branch_scope(uuid.uuid4()):
        with PipelineOps(_fail_if_used, uuid.uuid4(), "kenpom_sync:ratings", 100) as ops:
            # No legacy run row, so nothing to resume from -- the branch-scoped
            # ingestion job carries the durable state instead.
            assert ops.run_id is None
            assert ops.start_index == 0
