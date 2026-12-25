"""Focused tests for batched workspace descriptor enrichment."""

from __future__ import annotations

import uuid
from unittest.mock import Mock

import pytest

from backend.modules.assets import workspace_enrichment

pytestmark = pytest.mark.unit


def test_property_bound_avatar_does_not_stamp_unbound_entities(monkeypatch) -> None:
    project_id = uuid.uuid4()
    bound_id = uuid.uuid4()
    unbound_id = uuid.uuid4()
    rows = [
        {"kind": "entity", "id": bound_id},
        {"kind": "entity", "id": unbound_id},
    ]
    monkeypatch.setattr(
        workspace_enrichment,
        "bound_image_urls",
        lambda _session, _project_id, _entity_ids: {
            bound_id: "https://images.example.test/bound.png"
        },
    )

    workspace_enrichment.apply_workspace_avatars(Mock(), project_id, rows, {})

    assert rows[0]["avatar_url"] == f"/api/assets/entity/{bound_id}/avatar"
    assert rows[1]["avatar_url"] is None
