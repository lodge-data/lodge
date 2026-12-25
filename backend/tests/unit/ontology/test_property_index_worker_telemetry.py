"""Execution contracts for detached property-index worker attribution."""

from __future__ import annotations

import uuid
from unittest.mock import MagicMock

import pytest

from backend.workers.tabular_property_index import _tag_property_index_session

pytestmark = pytest.mark.unit


def test_application_tags_keep_exact_parent_and_distinguish_stages() -> None:
    parent = uuid.uuid4()
    session = MagicMock()

    for stage in ("load-entity-page", "index-properties", "commit-page"):
        _tag_property_index_session(session, parent, stage)

    names = [call.args[1]["name"] for call in session.execute.call_args_list]
    assert names == [
        f"pi:load:{parent.hex}",
        f"pi:index:{parent.hex}",
        f"pi:commit:{parent.hex}",
    ]
    assert len(set(names)) == 3
    assert all(parent.hex in name and len(name) <= 63 for name in names)


def test_application_tag_rejects_unregistered_stage() -> None:
    with pytest.raises(KeyError):
        _tag_property_index_session(MagicMock(), uuid.uuid4(), "unknown")
