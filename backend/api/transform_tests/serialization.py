"""Serialization helpers for transform test routes."""

from __future__ import annotations

from backend.models.transforms.tests import TransformTest, TransformTestSummary


def _summary(test: TransformTest) -> TransformTestSummary:
    return TransformTestSummary(
        id=test.id,
        transform_id=test.transform_id,
        name=test.name,
        description=test.description,
        last_outcome=test.last_outcome,
        last_run_at=test.last_run_at,
        fixture_input_count=len(test.fixture_inputs or {}),
        expected_row_count=len(test.expected_output or []),
    )
