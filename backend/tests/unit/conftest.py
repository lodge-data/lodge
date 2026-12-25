"""Fixtures for the shared run-lifecycle tests.

They live here rather than being imported into each test module because a
pytest fixture imported into a module shadows the import, which is a lint
error in this repo and a genuine source of confusion about which object a
test is using.
"""

from __future__ import annotations

from backend.tests.support.model_runner_fixtures import fake_jobs  # noqa: F401 - fixture export
from backend.tests.unit.misc.run_lifecycle_helpers import (  # noqa: F401 - fixture exports
    dispatches,
    probe_branch,
    register_probe_kind,
)
