from __future__ import annotations

import uuid

import pytest

from backend.core.agent.ontology_correction_temporal import (
    ObservationDeletion,
    ensure_main_observation_deletions,
)
from backend.core.ontology.branch_scope import project_branch_scope


def test_observation_deletion_fails_closed_in_branch() -> None:
    deletion = ObservationDeletion(
        observation_id=uuid.uuid4(),
        entity_id=uuid.uuid4(),
        property_name="occupation",
        evidence="Delete the reviewed stale observation.",
    )

    with (
        project_branch_scope(uuid.uuid4()),
        pytest.raises(
            ValueError,
            match="time-series observation deletions must target Main",
        ),
    ):
        ensure_main_observation_deletions([deletion])
