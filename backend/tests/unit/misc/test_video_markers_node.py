"""The "Publish video markers" step: registration, typed wiring, and marker planning."""

from __future__ import annotations

import uuid

import pytest

import backend.modules.managed_pipelines.video_markers_runtime as runtime
from backend.models.pipelines.schemas import ManagedPipelineNodeSpec
from backend.modules.managed_pipelines.errors import ManagedPipelineValidationError
from backend.modules.managed_pipelines.node_roles import VIDEO_MARKERS_ROLE, emitted_roles
from backend.modules.managed_pipelines.nodes.registry import list_node_definitions
from backend.modules.managed_pipelines.property_writeback_lookup import EntityMatch
from backend.modules.managed_pipelines.typed_io.common import (
    DOWNSTREAM_CONSUMER_KINDS,
    UPSTREAM_PRODUCER_KINDS,
    UpstreamLinkError,
)
from backend.modules.managed_pipelines.typed_io.links import (
    iter_upstream_links,
    validate_upstream_link,
)

VIDEO_ID = uuid.UUID("00000000-0000-4000-8000-0000000000aa")
WORKSPACE_ID = uuid.UUID("00000000-0000-4000-8000-0000000000bb")
SOURCE = "pipeline:def:markers"


def _settings(**overrides: object) -> runtime.VideoMarkerSettings:
    base: dict[str, object] = {
        "video_id": VIDEO_ID,
        "label": "Possession #{n}",
        "start_field": "start",
    }
    base.update(overrides)
    return runtime.VideoMarkerSettings(**base)  # type: ignore[arg-type]


def _plan(
    rows: list[dict[str, object]],
    *,
    settings: runtime.VideoMarkerSettings | None = None,
    duration: float | None = 100.0,
    entity_ids: dict[str, uuid.UUID] | None = None,
    ambiguous: set[str] | None = None,
) -> runtime.MarkerPlan:
    return runtime.plan_markers(
        settings or _settings(),
        rows,
        workspace_id=WORKSPACE_ID,
        source=SOURCE,
        duration_seconds=duration,
        entity_ids=entity_ids or {},
        ambiguous_keys=ambiguous or set(),
        node_key="markers",
    )


def test_the_step_is_registered_as_a_row_consumer_with_a_video_picker() -> None:
    definition = next(
        item for item in list_node_definitions() if item.node_type == "video_annotations"
    )
    assert definition.label == "Publish video markers"
    assert definition.runtime_handler == "video_annotations"
    assert definition.executable_required_config == {"video_id", "label", "start_field"}
    properties = definition.draft_config_schema["properties"]
    assert properties["video_id"]["x-lodge-picker"] == "video"
    assert properties["entity_type"]["x-lodge-picker"] == "entity_type"
    assert "video_annotations" in DOWNSTREAM_CONSUMER_KINDS
    assert "video_annotations" not in UPSTREAM_PRODUCER_KINDS
    assert emitted_roles("video_annotations", {}) == (VIDEO_MARKERS_ROLE,)


def _spec(node_key: str, node_type: str, **config: object) -> ManagedPipelineNodeSpec:
    return ManagedPipelineNodeSpec(node_key=node_key, node_type=node_type, config=config)


def test_model_predictions_wire_into_markers_and_a_context_table_wires_into_the_model() -> None:
    model = _spec(
        "predict",
        "model_predict",
        model_version_id=str(uuid.uuid4()),
        prediction_video_id=str(VIDEO_ID),
        context_upstream_node_key="plays",
    )
    plays = _spec("plays", "connector_sync")
    markers = _spec(
        "markers",
        "video_annotations",
        video_id=str(VIDEO_ID),
        label="x",
        start_field="start",
        upstream_node_key="predict",
    )
    assert {(node.node_key, key) for node, key in iter_upstream_links([model, markers])} == {
        ("predict", "plays"),
        ("markers", "predict"),
    }
    # Neither declaration reads the database: predictions and the context
    # table are only known when the run produces them.
    validate_upstream_link(None, downstream=markers, upstream=model, project=None)  # type: ignore[arg-type]
    validate_upstream_link(None, downstream=model, upstream=plays, project=None)  # type: ignore[arg-type]


def test_a_markers_step_cannot_feed_another_step() -> None:
    markers = _spec("markers", "video_annotations", video_id=str(VIDEO_ID))
    writer = _spec("write", "property_writeback", upstream_node_key="markers")
    with pytest.raises(UpstreamLinkError, match="cannot"):
        validate_upstream_link(None, downstream=writer, upstream=markers, project=None)  # type: ignore[arg-type]


def test_a_blank_context_key_is_refused() -> None:
    model = _spec("predict", "model_predict", context_upstream_node_key=7)
    with pytest.raises(UpstreamLinkError, match="context_upstream_node_key"):
        iter_upstream_links([model])


def test_settings_name_every_missing_key_and_reject_a_bad_video_id() -> None:
    with pytest.raises(ManagedPipelineValidationError, match="video_id, label, start_field"):
        runtime.settings_from_config({})
    with pytest.raises(ManagedPipelineValidationError, match="UUID"):
        runtime.settings_from_config({"video_id": "nope", "label": "x", "start_field": "t"})


def test_entity_matching_is_parsed_only_when_an_entity_type_is_given() -> None:
    plain = runtime.settings_from_config(
        {"video_id": str(VIDEO_ID), "label": "x", "start_field": "t", "match_by": "bogus"}
    )
    assert plain.match is None
    linked = runtime.settings_from_config(
        {
            "video_id": str(VIDEO_ID),
            "label": "x",
            "start_field": "t",
            "entity_type": "possession",
            "match_by": "property",
            "match_property": "possession_key",
        }
    )
    assert linked.match == EntityMatch("property", "possession_key", "possession_key")
    with pytest.raises(ManagedPipelineValidationError, match="match_property"):
        runtime.settings_from_config(
            {
                "video_id": str(VIDEO_ID),
                "label": "x",
                "start_field": "t",
                "entity_type": "possession",
                "match_by": "property",
            }
        )


def test_point_and_range_markers_render_their_labels() -> None:
    plan = _plan(
        [{"n": 3.0, "start": 12.5, "end": 20}, {"n": 4, "start": "30", "end": None}],
        settings=_settings(end_field="end", note="from {n}"),
    )
    assert [(m.start_seconds, m.end_seconds, m.label, m.note) for m in plan.markers] == [
        (12.5, 20.0, "Possession #3", "from 3"),
        (30.0, None, "Possession #4", "from 4"),
    ]
    assert all(marker.source == SOURCE for marker in plan.markers)
    assert plan.marker_rows == [0, 1]


def test_a_list_of_times_places_one_marker_each_and_blank_times_are_counted() -> None:
    plan = _plan(
        [
            {"n": 1, "start": "[1.0, 2.5]"},
            {"n": 2, "start": [7, 8]},
            {"n": 3, "start": None},
            {"n": 4, "start": "[]"},
        ],
    )
    assert [marker.start_seconds for marker in plan.markers] == [1.0, 2.5, 7.0, 8.0]
    assert plan.marker_rows == [0, 0, 1, 1]
    assert plan.rows_without_time == 2
    assert plan.row_errors == 0


@pytest.mark.parametrize(
    "row,settings_overrides,message",
    [
        ({"n": 1, "start": -1}, {}, "negative"),
        ({"n": 1, "start": 101}, {}, "past the end"),
        ({"n": 1, "start": 5, "end": 4}, {"end_field": "end"}, "ends before"),
        ({"n": 1, "start": [1, 2], "end": 4}, {"end_field": "end"}, "one end for 2"),
        ({"n": 1, "start": "soon"}, {}, "not a time"),
        ({"n": 1, "start": float("nan")}, {}, "finite"),
        ({"n": 1, "start": "[1, null]"}, {}, "empty value"),
        ({"n": None, "start": 1}, {"label": "{n}"}, "label is empty"),
        ({"n": "x" * 241, "start": 1}, {"label": "{n}"}, "longer than 240"),
    ],
)
def test_invalid_rows_are_reported_and_place_nothing(
    row: dict[str, object], settings_overrides: dict[str, object], message: str
) -> None:
    plan = _plan([row], settings=_settings(**settings_overrides))
    assert plan.markers == []
    assert plan.row_errors == 1
    assert message in plan.error_samples[0]["message"]


def test_marker_ids_are_stable_across_runs_and_unique_within_one() -> None:
    rows = [{"n": 1, "start": 1}, {"n": 2, "start": 2}]
    first = [marker.id for marker in _plan(rows).markers]
    assert first == [marker.id for marker in _plan(rows).markers]
    assert len(set(first)) == 2


def test_markers_link_to_the_entity_their_row_names() -> None:
    entity = uuid.uuid4()
    settings = _settings(
        entity_type="possession",
        match=EntityMatch("property", "key", "possession_key"),
    )
    plan = _plan(
        [
            {"n": 1, "start": 1, "key": "g1-1"},
            {"n": 2, "start": 2, "key": "g1-2"},
            {"n": 3, "start": 3, "key": "dup"},
            {"n": 4, "start": 4, "key": "g1-1"},
        ],
        settings=settings,
        entity_ids={"g1-1": entity},
        ambiguous={"dup"},
    )
    assert [marker.entity_id for marker in plan.markers] == [entity, None, None, entity]
    assert (plan.linked, plan.unmatched, plan.ambiguous) == (2, 1, 1)
    # Two rows naming one entity still get two distinct markers.
    assert len({marker.id for marker in plan.markers}) == 4


def test_misspelled_columns_are_refused_before_anything_is_written() -> None:
    rows = [{"n": 1, "start": 1}]
    runtime.require_row_columns(_settings(), rows)
    runtime.require_row_columns(_settings(), [])
    runtime.require_row_columns(_settings(start_field="nested.start"), rows)
    with pytest.raises(ManagedPipelineValidationError) as excinfo:
        runtime.require_row_columns(_settings(start_field="strat", label="#{m}"), rows)
    message = str(excinfo.value)
    assert "start_field names 'strat'" in message
    assert "label names 'm'" in message
    assert "columns: n, start" in message


def test_only_an_untouched_marker_keeps_its_pipeline_source() -> None:
    from backend.models.video import VideoAnnotation
    from backend.modules.assets.video_annotation_links import owned_marker_sources

    placed = VideoAnnotation(start_seconds=1, label="Possession #1", source=SOURCE)
    edited = VideoAnnotation(start_seconds=2, label="Possession #2", source=SOURCE)
    stored = [placed.model_dump(mode="json"), edited.model_dump(mode="json")]
    claimed = VideoAnnotation(start_seconds=3, label="Mine", source=SOURCE)
    result = owned_marker_sources(
        stored,
        [placed, edited.model_copy(update={"label": "Fast break"}), claimed],
    )
    assert [marker.source for marker in result] == [SOURCE, None, None]


def test_a_placed_marker_remembers_its_step_through_edits_and_clients_cannot_claim_one() -> None:
    from backend.models.video import VideoAnnotation
    from backend.modules.assets.video_annotation_links import owned_marker_sources

    legacy = VideoAnnotation(start_seconds=1, label="Possession #1", source=SOURCE)
    stored = [legacy.model_dump(mode="json", exclude={"placed_by"})]
    untouched = owned_marker_sources(stored, [legacy])[0]
    assert (untouched.source, untouched.placed_by) == (SOURCE, SOURCE)

    moved = owned_marker_sources(stored, [legacy.model_copy(update={"start_seconds": 4})])[0]
    assert (moved.source, moved.placed_by) == (None, SOURCE)
    moved_again = owned_marker_sources(
        [moved.model_dump(mode="json")],
        [moved.model_copy(update={"start_seconds": 5, "placed_by": None})],
    )[0]
    assert moved_again.placed_by == SOURCE

    claimed = VideoAnnotation(start_seconds=3, label="Mine", placed_by=SOURCE)
    assert owned_marker_sources(stored, [claimed])[0].placed_by is None


def test_plan_stamps_each_marker_with_the_step_that_placed_it() -> None:
    plan = _plan([{"n": 1, "start": 2.0}])
    assert [marker.placed_by for marker in plan.markers] == [SOURCE]


def test_moved_and_deleted_markers_become_corrections_for_their_linked_entity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.api import video_marker_corrections as corrections
    from backend.models.video import VideoAnnotation
    from backend.modules.managed_pipelines.video_marker_steps import CorrectionProperties

    possession, paint = "pipeline:d:possessions", "pipeline:d:paint"
    crossing = "pipeline:d:crossings"
    entity = uuid.uuid4()
    steps = {
        possession: CorrectionProperties(
            start="reviewed_start_video_s", end="reviewed_end_video_s", times=None
        ),
        paint: CorrectionProperties(start=None, end=None, times="reviewed_paint_touch_times"),
        crossing: CorrectionProperties(start=None, end="reviewed_crossing_end_s", times=None),
    }
    monkeypatch.setattr(
        corrections, "step_correction_properties", lambda _s, _p, step: steps.get(step)
    )

    def marker(
        start: float, step: str | None, end: float | None = None, linked: uuid.UUID = entity
    ) -> VideoAnnotation:
        return VideoAnnotation(
            start_seconds=start, end_seconds=end, label="m", entity_id=linked, placed_by=step
        )

    start = marker(40.0, possession, end=55.0)
    touches = [marker(48.0, paint), marker(50.0, paint), marker(52.0, paint)]
    by_hand = marker(60.0, None)
    unlisted = marker(70.0, "pipeline:d:unlisted")
    # A moved marker with no end corrects nothing on a step that fills only ends.
    instant = marker(80.0, crossing, linked=uuid.uuid4())
    stored = [start, *touches, by_hand, unlisted, instant]

    assert (
        corrections.marker_corrections(
            None, uuid.uuid4(), stored, [start, *touches, by_hand, unlisted, instant]
        )
        == {}
    )

    saved = [
        start.model_copy(update={"start_seconds": 25.0}),
        touches[0],
        touches[2].model_copy(update={"start_seconds": 51.5}),
        by_hand.model_copy(update={"start_seconds": 61.0}),
        unlisted.model_copy(update={"start_seconds": 71.0}),
        instant.model_copy(update={"start_seconds": 81.0}),
    ]
    assert corrections.marker_corrections(None, uuid.uuid4(), stored, saved) == {
        entity: {
            "reviewed_start_video_s": 25.0,
            "reviewed_end_video_s": 55.0,
            "reviewed_paint_touch_times": [48.0, 51.5],
        }
    }
