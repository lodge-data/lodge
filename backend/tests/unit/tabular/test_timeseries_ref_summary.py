"""The collapsed view of an entity's timelines, shared by the UI and the agent.

A merged entity carries one ``EntityTimeSeriesPropertyRef`` per contributing
source record, but :func:`read_entity_timeseries` unions those into a single
series. Listing raw refs would therefore show the same property N times while
reading it returns one timeline -- so both consumers go through this collapse.
"""

from __future__ import annotations

import uuid

from backend.models.tables.tabular_ontology import EntityTimeSeriesPropertyRef
from backend.modules.ontology.timeseries.service import summarize_timeseries_refs

PROJECT = uuid.uuid4()


def _ref(
    property_name: str,
    *,
    project_id: uuid.UUID = PROJECT,
    value_type: str = "string",
) -> EntityTimeSeriesPropertyRef:
    return EntityTimeSeriesPropertyRef(
        id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        project_id=project_id,
        entity_id=uuid.uuid4(),
        mapping_id=uuid.uuid4(),
        datatable_id=uuid.uuid4(),
        property_name=property_name,
        value_type=value_type,
        timestamp_column="season",
        value_column=property_name,
        identity_filter={"coach_name": "Rickard Penlow"},
        identity_filter_key="coach_name=Rickard Penlow",
    )


def test_merged_refs_collapse_to_one_row_carrying_the_source_count() -> None:
    summaries = summarize_timeseries_refs(
        [_ref("position"), _ref("position"), _ref("position")],
        project_id=PROJECT,
    )

    assert len(summaries) == 1
    assert summaries[0].property_name == "position"
    assert summaries[0].source_count == 3


def test_distinct_properties_stay_separate_and_sorted() -> None:
    summaries = summarize_timeseries_refs(
        [_ref("position"), _ref("conference"), _ref("position")],
        project_id=PROJECT,
    )

    assert [(s.property_name, s.source_count) for s in summaries] == [
        ("conference", 1),
        ("position", 2),
    ]


def test_refs_pointing_outside_the_entitys_project_are_dropped() -> None:
    """Mirrors the read path's cross-project refusal.

    Only the materializer writes refs, but a ref-writing bug must not turn
    into a cross-project disclosure of what another project tracks.
    """
    summaries = summarize_timeseries_refs(
        [_ref("position"), _ref("salary", project_id=uuid.uuid4())],
        project_id=PROJECT,
    )

    assert [s.property_name for s in summaries] == ["position"]


def test_no_refs_yields_no_rows() -> None:
    assert summarize_timeseries_refs([], project_id=PROJECT) == []
