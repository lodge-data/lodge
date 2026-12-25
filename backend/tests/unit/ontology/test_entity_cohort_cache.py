"""Cohort results require a source revision before they can be shared."""

from backend.api.ontology.entity_cohort_cache import storable_cohort


def test_caller_specific_empty_projection_is_not_shared() -> None:
    result = {
        "summary_projection": {"fresh": True, "revision": None},
        "summary_index": {"measures": {}, "windows": [], "available_windows": []},
        "effective_limit": 0,
    }
    assert storable_cohort(result) is None

    result["summary_projection"]["revision"] = "source-revision"
    assert storable_cohort(result) is not None
