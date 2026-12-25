"""Progress must never be published on the heartbeat pool.

The heartbeat engine is deliberately tiny -- ``pool_size=1``, ``max_overflow=2``
-- because liveness must never queue behind work. A lease renewal that cannot
get a connection within ``pool_timeout`` looks exactly like a dead worker, and
the reclaim sweep then re-dispatches a run that is still going. That is the
double-dispatch the whole lifecycle exists to prevent.

Progress writes at *work* frequency: once per batch, per stage, per few
thousand rows. Pointing those at the heartbeat pool is the one configuration
guaranteed to starve it. Pointing long-running work at the progress pool would
cause the inverse failure: progress and cancellation would queue behind the
work they control. These tests keep both reserved pools single-purpose.

Written as a source scan rather than a runtime assertion because the failure
needs concurrency *and* load to reproduce: it passes in every test that runs
one worker, which is every test. The mistake is only visible in the code.
"""

from __future__ import annotations

import pathlib
import re

import pytest

pytestmark = pytest.mark.contract

#: The repository root. This file sits at backend/tests/contracts/architecture/,
#: so the fourth parent is the root and the third would be ``backend`` itself --
#: which silently scanned nothing, since the glob below is rooted at ``backend``.
_ROOT = pathlib.Path(__file__).resolve().parents[4]

#: ``session_factory=`` bound to the heartbeat factory, however it was imported
#: (``heartbeat_session``, ``sessions.heartbeat_session``).
_OFFENDING = re.compile(r"session_factory\s*=\s*(?:[\w.]+\.)?heartbeat_session\b")

#: The heartbeat's own machinery is the one legitimate user of that pool.
_ALLOWED = {"backend/core/runtime/lease.py", "backend/core/runtime/sessions.py"}


def test_no_call_site_publishes_progress_on_the_heartbeat_pool() -> None:
    offenders: list[str] = []
    for path in sorted(_ROOT.rglob("backend/**/*.py")):
        rel = path.relative_to(_ROOT).as_posix()
        if rel in _ALLOWED:
            continue
        try:
            source = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        for number, line in enumerate(source.splitlines(), start=1):
            if _OFFENDING.search(line):
                offenders.append(f"{rel}:{number}")

    assert not offenders, (
        "These call sites publish progress on the heartbeat pool "
        "(pool_size=1, max_overflow=2). Progress writes at work frequency and "
        "will exhaust it, which times out a lease renewal, which reclaims a "
        "live run. Pass the worker session factory instead "
        "(runtime.get_session). Offenders: " + "; ".join(offenders)
    )


def test_materialization_progress_uses_the_reserved_progress_pool() -> None:
    source = (_ROOT / "backend/workers/tabular_materialization.py").read_text(encoding="utf-8")
    assert "MaterializationProgress(progress_session," in source
    assert "MaterializationProgress(runtime.get_session," not in source


def test_branch_run_progress_and_cancellation_use_the_reserved_progress_pool() -> None:
    """A merge holds a work-pool connection for its whole transaction.

    Its per-batch progress writes and cancel checks queued for a second work
    connection; with every actor thread holding one and materialization
    borrowing the spare headroom, that checkout timed out after 30s and failed
    a production merge.
    """

    source = (_ROOT / "backend/workers/project_branches.py").read_text(encoding="utf-8")
    assert "session_factory=progress_session," in source
    assert "with progress_session() as cancel_session:" in source
    assert "session_factory=runtime.get_session," not in source
