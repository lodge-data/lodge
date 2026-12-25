"""Real PostgreSQL coverage for bounded cohort source paging."""

from datetime import datetime, timezone

import pytest

from backend.models.base import utcnow
from backend.modules.ontology.timeseries.cache_write import rebuild_cache_for_mapping
from backend.modules.ontology.timeseries.cohort import discover_cached_cohort_sources
from backend.modules.ontology.timeseries.summary import HistorySummaryRequest
from backend.tests.integration.tabular.test_normalized_timeseries_cache import prepare

pytestmark = pytest.mark.integration


def test_cached_cohort_source_discovery_supports_bounded_keyset_pages(
    db_session, project, monkeypatch
):
    _, source, _, mapping, _ = prepare(db_session, project, monkeypatch)
    rebuild_cache_for_mapping(
        db_session, mapping_id=mapping.id, tenant_id=project.tenant_id, now=utcnow()
    )
    db_session.commit()
    request = HistorySummaryRequest(
        start=datetime(2023, 1, 1, tzinfo=timezone.utc),
        end=datetime(2023, 3, 31, tzinfo=timezone.utc),
        anchor_property="score",
    )

    first_page = discover_cached_cohort_sources(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        request=request,
        property_names=["score"],
        group_filters={},
        source_limit=1,
    )
    next_page = discover_cached_cohort_sources(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        request=request,
        property_names=["score"],
        group_filters={},
        source_id_after=source.id,
        source_limit=1,
    )

    assert [item.source_ref_id for item in first_page] == [source.id]
    assert next_page == []
