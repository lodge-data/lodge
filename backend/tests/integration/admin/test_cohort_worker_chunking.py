"""Larger worker batches preserve complete canonical-owner chunks."""

import uuid
from datetime import datetime, timezone

import pytest

from backend.modules.ontology.timeseries import cohort, cohort_execution
from backend.modules.ontology.timeseries.cohort import CohortSource, summarize_cached_cohort
from backend.modules.ontology.timeseries.summary import HistorySummaryRequest


@pytest.mark.parametrize(("chunk_size", "expected_sizes"), [(None, [2, 2, 2]), (6, [6])])
def test_chunk_size_keeps_canonical_owners_together(
    db_session, project, monkeypatch, chunk_size, expected_sizes
):
    owners = [uuid.uuid4() for _ in range(3)]
    sources = [
        CohortSource(uuid.uuid4(), uuid.uuid4(), owner) for owner in owners for _ in range(2)
    ]
    calls = []

    def capture(_session, *, query, sources, **_kwargs):
        calls.append((query, list(sources)))
        return []

    monkeypatch.setattr(cohort, "COHORT_QUERY_CHUNK_SIZE", 3)
    monkeypatch.setattr(cohort_execution, "query_cohort_rows", capture)
    summarize_cached_cohort(
        db_session,
        sources=sources,
        project_id=project.id,
        tenant_id=project.tenant_id,
        property_names=["score"],
        request=HistorySummaryRequest(
            start=datetime(2023, 1, 1, tzinfo=timezone.utc),
            end=datetime(2023, 3, 31, tzinfo=timezone.utc),
            anchor_property="score",
        ),
        group_filters={},
        chunk_size=chunk_size,
    )

    assert sorted(len(chunk) for _, chunk in calls) == expected_sizes
    assert all(query is cohort._COHORT_SUMMARY_QUERY for query, _ in calls)
    assert {source.owner_id for _, chunk in calls for source in chunk} == set(owners)
    assert all(
        sum(any(source.owner_id == owner for source in chunk) for _, chunk in calls) == 1
        for owner in owners
    )
