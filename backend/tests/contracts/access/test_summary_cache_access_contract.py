"""A shared summary cannot bypass the access layer's open-input proof."""

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from backend.modules.ontology.timeseries.summary import HistorySummaryRequest
from backend.modules.ontology.timeseries.summary_result_cache import (
    SummaryCacheContext,
    summary_cache_context,
)
from backend.modules.ontology.timeseries.summary_window_projection import read_window_projection
from backend.modules.permissions.data_access import caller_dependence, shared_reads


@pytest.mark.parametrize("projection", [None, {"measures": ["entity_count"]}])
def test_restricted_project_cannot_share_a_summary_without_open_input_proof(
    monkeypatch, projection
):
    project_id = uuid.uuid4()
    seen = []
    monkeypatch.setattr(shared_reads, "unrestricted_project_access", lambda *_: False)
    monkeypatch.setattr(
        caller_dependence,
        "summary_inputs_are_open",
        lambda _session, project: seen.append(project) or False,
    )
    session = SimpleNamespace(execute=lambda *a, **k: pytest.fail("unproved input was read"))
    request = HistorySummaryRequest(
        start=datetime(2025, 1, 1, tzinfo=UTC),
        end=datetime(2025, 12, 31, tzinfo=UTC),
        anchor_property="score",
        projection=projection,
    )
    assert (
        summary_cache_context(
            session,
            tenant_id=uuid.uuid4(),
            project_id=project_id,
            branch_id=None,
            property_names=frozenset({"score"}),
            request=request,
            allow_open_inputs=True,
        )
        is None
    )
    assert seen == [project_id]


def test_window_reuse_never_looks_up_unproved_inputs(monkeypatch):
    from backend.modules.ontology.timeseries import summary_projection

    monkeypatch.setattr(
        summary_projection, "_client", lambda: pytest.fail("unproved window index was read")
    )
    request = HistorySummaryRequest.model_validate(
        {
            "start": "2025-01-01T00:00:00Z",
            "end": "2025-01-31T00:00:00Z",
            "anchor_property": "score",
            "windows": [
                {"key": "january", "start": "2025-01-01T00:00:00Z", "end": "2025-01-31T00:00:00Z"}
            ],
            "projection": {"measures": ["entity_count"]},
        }
    )
    context = SummaryCacheContext(
        "unproved",
        stable_prefix="unproved",
        revision="revision",
        project_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        open_inputs=False,
    )
    assert read_window_projection(None, context, request, ["score"], {}) is None
