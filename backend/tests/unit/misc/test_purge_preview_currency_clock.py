"""The reviewed-preview check compares naive and aware timestamps on one clock."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from backend.modules.ontology.tabular_mapping.purge_preview import (
    assert_reviewed_mapping_purge_preview_current,
)

pytestmark = pytest.mark.unit


class _Session:
    def __init__(self, preview):
        self._results = [preview, None, None]

    def exec(self, _stmt):
        value = self._results.pop(0)
        return SimpleNamespace(first=lambda: value)


def test_naive_mapping_timestamp_compares_against_aware_preview_completion() -> None:
    """A Main-owned mapping's naive updated_at raised TypeError against completed_at."""

    completed = datetime(2026, 9, 2, 13, 33, tzinfo=timezone.utc)
    mapping = SimpleNamespace(
        id=uuid.uuid4(),
        tenant_id=None,
        project_id=uuid.uuid4(),
        project_branch_id=None,
        updated_at=datetime(2026, 9, 2, 13, 30),
        status="active",
    )
    preview = SimpleNamespace(id=uuid.uuid4(), completed_at=completed, scope="all")

    assert (
        assert_reviewed_mapping_purge_preview_current(
            _Session(preview), mapping=mapping, preview_run_id=preview.id
        )
        is preview
    )

    mapping.updated_at = (completed + timedelta(minutes=1)).replace(tzinfo=None)
    with pytest.raises(ValueError, match="changed after this preview"):
        assert_reviewed_mapping_purge_preview_current(
            _Session(preview), mapping=mapping, preview_run_id=preview.id
        )
