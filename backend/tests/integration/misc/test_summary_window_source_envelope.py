"""Window reuse must not change the sources used for a governed summary."""

from sqlalchemy import text

from backend.modules.ontology.timeseries import cohort
from backend.modules.ontology.timeseries.summary import HistorySummaryRequest
from backend.modules.ontology.timeseries.summary_cached_types import CachedCohortIndex
from backend.modules.ontology.timeseries.summary_index import build_summary_index
from backend.modules.ontology.timeseries.summary_window_projection import _covers, _slice_index
from backend.tests.integration.tabular.test_filtered_timeseries_candidates import _many_sources
from backend.tests.integration.tabular.test_timeseries_selective_cohort import _prepare


def test_wider_envelope_can_change_a_window_for_an_owner_with_multiple_sources(
    db_session, project, monkeypatch
):
    source_id, _ = _prepare(db_session, project, monkeypatch)
    _many_sources(db_session, source_id)
    # The first source has an anchor in January and a group value in February;
    # the others have their anchor in February and group value in January.
    db_session.execute(
        text("""
            UPDATE entity_timeseries_cache SET
              observed_at = ARRAY[CASE
                WHEN (source_ref_id = :source_id) = (property_name = 'score')
                THEN timestamp '2023-01-15' ELSE timestamp '2023-02-15' END],
              value_string = ARRAY[CASE WHEN property_name = 'score'
                                   THEN 'selected' ELSE 'guard' END],
              value_number = CASE WHEN property_name = 'score'
                             THEN ARRAY[1.0]::float8[] ELSE NULL END,
              value_type = CASE WHEN property_name = 'score' THEN 'number' ELSE 'string' END
            WHERE mapping_id = (
              SELECT mapping_id FROM entity_timeseries_source_refs WHERE id = :source_id
            )
        """),
        {"source_id": source_id},
    )
    db_session.commit()
    monkeypatch.setattr(cohort, "_assert_complete_normalized_coverage", lambda *a, **k: None)
    broad = HistorySummaryRequest.model_validate(
        {
            "start": "2023-01-01T00:00:00Z",
            "end": "2023-03-31T00:00:00Z",
            "anchor_property": "score",
            "group_by": ["zz"],
            "timestamp_mode": "none",
            "include_source_refs": False,
            "windows": [
                {"key": "jan", "start": "2023-01-01T00:00:00Z", "end": "2023-01-31T23:59:59Z"},
                {"key": "feb", "start": "2023-02-01T00:00:00Z", "end": "2023-02-28T23:59:59Z"},
            ],
            "projection": {"measures": ["entity_count", "group_count"]},
        }
    )
    narrow = broad.model_copy(update={"end": broad.windows[0].end, "windows": broad.windows[:1]})

    def build(request):
        args = {
            "project_id": project.id,
            "tenant_id": project.tenant_id,
            "request": request,
            "property_names": ["score", "zz"],
            "group_filters": {},
        }
        sources = cohort.discover_cached_cohort_sources(db_session, **args)
        rows = cohort.summarize_cached_cohort(db_session, sources=sources, **args)
        return sources, build_summary_index(rows, request)

    broad_sources, broad_index = build(broad)
    narrow_sources, narrow_index = build(narrow)
    sliced = _slice_index(CachedCohortIndex(broad_index, "revision", True), narrow)
    assert len(broad_sources) == 301 and len(narrow_sources) == 1
    assert sliced is not None
    assert [windows["jan"]["groups"] for windows in sliced.index["owners"].values()] == [
        ['{"zz":"guard"}']
    ]
    assert [windows["jan"]["groups"] for windows in narrow_index["owners"].values()] == [["{}"]]
    assert not _covers(broad, narrow)
