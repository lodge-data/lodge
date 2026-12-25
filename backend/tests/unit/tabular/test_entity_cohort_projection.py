"""Authorization behavior for cached aggregate projection rendering."""

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from backend.api.ontology import entity_cohort_projection
from backend.modules.ontology.entity_visibility import EntityPageRow
from backend.modules.ontology.timeseries.summary import HistorySummaryRequest
from backend.modules.ontology.timeseries.summary_result_cache import CachedCohortIndex

pytestmark = pytest.mark.unit


def test_empty_projection_is_refused_when_an_aggregate_owner_is_visible(monkeypatch) -> None:
    seen = []

    def visible_owner(_session, **kwargs):
        seen.append(kwargs)
        return SimpleNamespace(has_any=lambda: True)

    monkeypatch.setattr(entity_cohort_projection, "entity_visibility", visible_owner)
    result = entity_cohort_projection.empty_visible_projection(
        session=SimpleNamespace(),
        project_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        entity_type="player",
        property_filters=[],
        recorder=lambda *_args, **_kwargs: pytest.fail("a refused empty result is not recorded"),
        summary=HistorySummaryRequest(
            start=datetime(2025, 1, 1, tzinfo=UTC),
            end=datetime(2025, 12, 31, tzinfo=UTC),
            anchor_property="points",
            projection={"measures": ["entity_count"]},
        ),
        property_names=["points"],
        as_of=datetime(2025, 12, 31, tzinfo=UTC),
        requested_limit=100,
    )

    assert result is None
    assert seen[0]["operation"] == "aggregate"


def test_projection_counts_only_owners_whose_aggregate_properties_are_admitted(
    monkeypatch,
) -> None:
    """The governed owners are candidates; each must also admit its summary properties
    for the ``aggregate`` operation, or it contributes nothing to the counts."""

    admitted, refused = uuid.uuid4(), uuid.uuid4()
    seen_entities: list[uuid.UUID] = []
    seen_operations: list[str] = []

    def record_property_visibility(_session, *, entities, property_names, operation):
        seen_entities.extend(entity.id for entity in entities)
        seen_operations.append(operation)
        return {admitted: set(property_names), refused: set()}

    monkeypatch.setattr(
        entity_cohort_projection,
        "visible_timeseries_property_names",
        record_property_visibility,
    )
    recorded: list[str] = []

    summary = HistorySummaryRequest(
        start=datetime(2025, 1, 1, tzinfo=UTC),
        end=datetime(2025, 12, 31, tzinfo=UTC),
        anchor_property="points",
        projection={"measures": ["entity_count"]},
    )
    rows = {
        entity_id: EntityPageRow(
            entity_id=entity_id,
            sort_value=None,
            entity_type="player",
            canonical_name=name,
            mention_count=1,
        )
        for entity_id, name in ((admitted, "Ada"), (refused, "Bea"))
    }

    result = entity_cohort_projection.render_cohort_projection(
        session=SimpleNamespace(),
        project_id=uuid.uuid4(),
        recorder=lambda _session, *, surface, details: recorded.append(surface),
        summary=summary,
        cached_index=CachedCohortIndex({"owners": {}}, "revision", True),
        ordered_ids=[admitted, refused],
        visible_by_id=rows,
        property_names=["points"],
        as_of=datetime(2025, 12, 31, tzinfo=UTC),
        requested_limit=100,
    )

    assert recorded == ["ontology.timeseries_summary_cohort_projection"]
    assert seen_entities == [admitted, refused]
    assert seen_operations == ["aggregate"]
    assert result["effective_limit"] == 1
