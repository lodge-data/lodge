"""Scratch reconstruction cannot turn partial verification into a baseline."""
# ruff: noqa: F811

import pytest

from backend.tests.integration.pipelines.test_bounded_recovery_worker import (
    test_actual_recovery_worker_preserves_outputs_and_certifies_bounded_index as _actual_worker,
)
from backend.tests.integration.ontology.test_certified_identity_delta import native_case  # noqa: F401


@pytest.mark.parametrize("native_case", ["time_series"], indirect=True)
def test_reconstruction_admission_requires_complete_output_verification(
    db_session, session_factory, project, monkeypatch, native_case
):
    _actual_worker(
        db_session,
        session_factory,
        project,
        monkeypatch,
        native_case,
        resume="reclaimed",
        damage="incomplete_history",
    )
