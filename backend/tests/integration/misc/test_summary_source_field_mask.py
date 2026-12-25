"""A source's hidden fields never contribute to a merged summary."""

import pytest

from backend.modules.ontology.timeseries.cohort import (
    CohortSource,
    discover_cached_cohort_sources,
    summarize_cached_cohort,
)
from tests.integration.misc.test_summary_subset_equivalence import (
    PROPERTIES,
    _shape,
    published,  # noqa: F401
)

pytestmark = pytest.mark.integration


def _sum(result, field):
    return sum(
        (row["values"].get(field, {}).get("sum") or 0) for rows in result.values() for row in rows
    )


def _observations(result):
    return sum(row["observation_count"] for rows in result.values() for row in rows)


@pytest.mark.parametrize("overlap", [False, True])
def test_hidden_source_field_is_excluded_without_losing_other_fields(
    db_session,
    project,
    published,  # noqa: F811
    overlap,
):
    shape = _shape(project, {"season": ["2025-26"]})
    sources = discover_cached_cohort_sources(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        request=shape.request,
        property_names=PROPERTIES,
        group_filters=shape.group_filters,
    )
    first, other = sources[:2]
    second = CohortSource(other.source_ref_id, other.source_entity_id, first.owner_id)

    def build(selected, denied=None):
        return summarize_cached_cohort(
            db_session,
            sources=selected,
            project_id=project.id,
            tenant_id=project.tenant_id,
            property_names=PROPERTIES,
            request=shape.request,
            group_filters=shape.group_filters,
            denied_source_fields=denied,
        )

    admitted = build([first]) if overlap else {}
    restricted = build([first, second] if overlap else [second], [f"{second.source_ref_id}/points"])
    assert _sum(restricted, "points") == _sum(admitted, "points")
    assert _observations(restricted) > _observations(admitted)
