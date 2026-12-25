"""An oversized summary remains complete in the real Postgres snapshot."""

from datetime import UTC, datetime
from uuid import uuid4

import fakeredis
import pytest

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.modules.ontology.timeseries import summary_projection_cache as cache
from backend.modules.ontology.timeseries.summary import HistorySummaryRequest
from backend.modules.ontology.timeseries.summary_result_cache import SummaryCacheContext

pytestmark = pytest.mark.integration


def test_oversized_summary_round_trips_from_postgres(db_session, project, admin_user, monkeypatch):
    redis = fakeredis.FakeRedis()
    monkeypatch.setattr(cache, "_client", lambda: redis)
    monkeypatch.setattr(cache, "_MAX_INDEX_CACHE_BYTES", 1)
    monkeypatch.setattr(cache, "_MAX_COHORT_CACHE_BYTES", 1)
    context = SummaryCacheContext(
        "ontology:timeseries-summary:v12:test:current:shape",
        stable_prefix="ontology:timeseries-summary:v12:test:shape",
        revision="current",
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    request = HistorySummaryRequest(
        start=datetime(2020, 1, 1, tzinfo=UTC),
        end=datetime(2020, 12, 31, tzinfo=UTC),
        anchor_property="role",
        projection={"measures": ["entity_count"]},
    )
    owner_id = uuid4()
    summaries = {owner_id: [{"group": {}, "values": {"games": {"count": 3}}}]}
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(admin_user.id))),
    ):
        cache.write_cached_cohort_summaries(context, summaries, request=request, session=db_session)

        index = cache.read_cached_cohort_index(context, session=db_session)
        projection = cache.read_cached_cohort_projection(context, session=db_session)
        assert index is not None and index.fresh and set(index.index["owners"]) == {str(owner_id)}
        assert projection is not None and projection.fresh and projection.summaries == summaries
    with tenant_scope(uuid4()), principal_scope(AccessPrincipal("user", str(admin_user.id))):
        assert cache.read_cached_cohort_index(context, session=db_session) is None
        assert cache.read_cached_cohort_projection(context, session=db_session) is None
    assert not any(b"cohort-" in key for key in redis.keys("*"))
