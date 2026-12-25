"""Pipeline contract test fixtures.

Reuses the API suite's no-op managed-pipeline enqueue stub so contract
tests that start runs stay hermetic (no dramatiq broker) and advance
runs explicitly when they assert on executed state.
"""

from __future__ import annotations

from backend.tests.api.conftest import (  # noqa: F401
    stub_managed_pipeline_enqueue,
)
