from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from backend.modules.ontology.spatial import frame_graph

pytestmark = pytest.mark.unit


class _Rows:
    def __init__(self, rows):
        self.rows = rows

    def all(self):
        return self.rows


class _Session:
    def __init__(self, rows):
        self.rows = rows

    def exec(self, _query):
        return _Rows(self.rows)


def _model():
    return SimpleNamespace(
        id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        project_branch_id=None,
    )


@pytest.mark.parametrize("recent", [False, True])
def test_frame_reads_apply_append_only_review_decisions(monkeypatch, recent: bool) -> None:
    source_row = SimpleNamespace(id=uuid.uuid4())
    effective_row = SimpleNamespace(id=source_row.id, review_status="proposed")
    calls = []

    def apply_reviews(session, rows):
        calls.append((session, rows))
        return [effective_row], {}

    monkeypatch.setattr(frame_graph, "apply_effective_transform_reviews", apply_reviews)
    session = _Session([source_row])
    now = datetime.now(timezone.utc)

    result = (
        frame_graph.recent_frame_transform_claims(
            session,
            model=_model(),
            as_of=now,
            window=timedelta(milliseconds=250),
        )
        if recent
        else frame_graph.latest_frame_transforms(session, model=_model(), as_of=now)
    )

    assert result == [effective_row]
    assert calls == [(session, [source_row])]
