"""Only row-shaped summaries need slices for narrower reads."""

import pytest

from backend.modules.ontology.timeseries import summary_projection
from backend.tests.unit.tabular.test_summary_projection_durability import (
    _context,
    _descriptor,
    _refreshable,
    redis_client,  # noqa: F401
    rows,  # noqa: F401
    session,  # noqa: F401
)
from backend.tests.support.worker_job_helpers import client as client


@pytest.mark.parametrize("aggregate", [False, True])
@pytest.mark.usefixtures("redis_client")
def test_refresh_slices_only_row_shapes(request, monkeypatch, aggregate):
    db_session = request.getfixturevalue("session")
    _refreshable(monkeypatch, _context("r1"))
    descriptor = _descriptor()
    if not aggregate:
        descriptor["request"]["projection"] = None
    published, ensured = [], []
    monkeypatch.setattr(summary_projection, "publish_pages", lambda *_a, **_k: None)
    monkeypatch.setattr(summary_projection, "ensure_pages", lambda *_a, **_k: None)
    monkeypatch.setattr(summary_projection, "ensure_requested_proof", lambda *_a, **_k: None)
    monkeypatch.setattr(summary_projection, "publish_slices", lambda *_a: published.append(True))
    monkeypatch.setattr(summary_projection, "ensure_slices", lambda *_a: ensured.append(True))

    assert summary_projection.refresh_summary_shape(db_session, descriptor) is True
    assert summary_projection.refresh_summary_shape(db_session, descriptor) is False
    assert len(published) == (0 if aggregate else 1)
    assert len(ensured) == (0 if aggregate else 1)
