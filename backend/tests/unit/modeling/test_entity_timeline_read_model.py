"""The pure aggregation behind the annotated entity timeline.

Every function here runs on constructed model objects: the classification of an
interval into a marker or a bar, the per-lane cap, the sampling that keeps a
truncated lane honest, and the density histogram. None of it needs a database,
and all of it is what the profile timeline draws.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta

import pytest

from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.modules.ontology.read_models.entity_timeline import (
    DENSITY_BUCKETS,
    TimelineAnnotation,
    _annotation,
    _density,
    _evenly_sampled,
    _lane,
    humanize_relationship_type,
)

pytestmark = pytest.mark.unit

PROJECT_ID = uuid.uuid4()
PLAYER_ID = uuid.uuid4()
TEAM_ID = uuid.uuid4()


def _entity(entity_id: uuid.UUID, name: str, entity_type: str) -> Entity:
    return Entity(
        id=entity_id,
        project_id=PROJECT_ID,
        tenant_id=None,
        canonical_name=name,
        entity_type=entity_type,
        properties={},
        archived_at=None,
    )


def _relationship(
    relationship_type: str,
    valid_from: datetime | None,
    valid_to: datetime | None,
    *,
    properties: dict | None = None,
) -> EntityRelationship:
    return EntityRelationship(
        id=uuid.uuid4(),
        project_id=PROJECT_ID,
        tenant_id=None,
        from_entity_id=PLAYER_ID,
        to_entity_id=TEAM_ID,
        relationship_type=relationship_type,
        properties=properties or {},
        valid_from=valid_from,
        valid_to=valid_to,
    )


def _annotate(relationship: EntityRelationship) -> TimelineAnnotation:
    annotation = _annotation(
        relationship,
        canonical_from_entity_id=PLAYER_ID,
        canonical_to_entity_id=TEAM_ID,
        current_canonical_entity_id=PLAYER_ID,
        endpoints={TEAM_ID: _entity(TEAM_ID, "Wisconsin Badgers", "team")},
    )
    assert annotation is not None
    return annotation


def _event(index: int) -> TimelineAnnotation:
    stamp = datetime(2024, 1, 1) + timedelta(days=index)
    return TimelineAnnotation(
        id=str(uuid.uuid4()),
        kind="event",
        label=f"Game {index}",
        relationship_type="played_in",
        relationship_label="Played in",
        direction="outgoing",
        target_entity_id=str(uuid.uuid4()),
        target_entity_type="game",
        start=stamp,
        end=stamp,
        open_start=False,
        open_end=False,
    )


def _span(index: int) -> TimelineAnnotation:
    start = datetime(2020, 1, 1) + timedelta(days=index)
    return TimelineAnnotation(
        id=str(uuid.uuid4()),
        kind="span",
        label=f"Team {index}",
        relationship_type="played_in",
        relationship_label="Played in",
        direction="outgoing",
        target_entity_id=str(uuid.uuid4()),
        target_entity_type="team",
        start=start,
        end=start + timedelta(days=365),
        open_start=False,
        open_end=False,
    )


class TestAnnotationKind:
    def test_a_single_instant_interval_is_an_event(self) -> None:
        # One dated observation -- one game -- writes valid_from == valid_to.
        # Read as a span it would draw a zero-width bar nobody can click.
        stamp = datetime(2025, 2, 14, 19, 0)
        annotation = _annotate(_relationship("played_in", stamp, stamp))
        assert annotation.kind == "event"
        assert annotation.end == stamp
        assert annotation.open_start is False
        assert annotation.open_end is False

    def test_a_closed_range_is_a_span(self) -> None:
        annotation = _annotate(
            _relationship("plays_for", datetime(2023, 6, 1), datetime(2026, 4, 1))
        )
        assert annotation.kind == "span"
        assert annotation.open_start is False
        assert annotation.open_end is False

    def test_an_unclosed_range_is_an_open_ended_span(self) -> None:
        annotation = _annotate(_relationship("plays_for", datetime(2023, 6, 1), None))
        assert annotation.kind == "span"
        assert annotation.open_end is True
        assert annotation.open_start is False
        assert annotation.end is None

    def test_an_unopened_range_starts_at_its_close(self) -> None:
        # "Through 2019" carries no start. Placing it needs an instant, and the
        # only one stated is the close, so the span is anchored there and
        # flagged open so the UI can draw the missing side.
        annotation = _annotate(_relationship("plays_for", None, datetime(2019, 5, 1)))
        assert annotation.start == datetime(2019, 5, 1)
        assert annotation.open_start is True
        assert annotation.open_end is False

    def test_the_far_endpoint_supplies_the_plain_language_label(self) -> None:
        annotation = _annotate(_relationship("plays_for", datetime(2023, 6, 1), None))
        assert annotation.label == "Wisconsin Badgers"
        assert annotation.relationship_label == "Plays for"
        assert annotation.direction == "outgoing"
        assert annotation.target_entity_id == str(TEAM_ID)

    def test_an_unreadable_endpoint_leaves_no_name_and_no_id(self) -> None:
        # The edge is not the secret; the identity at its far end is. A
        # timeline must not leak it through a label or a navigable id.
        annotation = _annotation(
            _relationship("plays_for", datetime(2023, 6, 1), None),
            canonical_from_entity_id=PLAYER_ID,
            canonical_to_entity_id=TEAM_ID,
            current_canonical_entity_id=PLAYER_ID,
            endpoints={},
        )
        assert annotation is not None
        assert annotation.label == "Restricted"
        assert annotation.target_entity_id is None

    def test_an_incoming_edge_names_the_other_side(self) -> None:
        annotation = _annotation(
            _relationship("employs", datetime(2023, 6, 1), None),
            canonical_from_entity_id=TEAM_ID,
            canonical_to_entity_id=PLAYER_ID,
            current_canonical_entity_id=PLAYER_ID,
            endpoints={TEAM_ID: _entity(TEAM_ID, "Wisconsin Badgers", "team")},
        )
        assert annotation is not None
        assert annotation.direction == "incoming"
        assert annotation.label == "Wisconsin Badgers"


class TestLaneCap:
    def test_a_lane_under_the_cap_keeps_every_annotation_and_no_density(self) -> None:
        lane = _lane("played_in:outgoing", "Played in", [_event(i) for i in range(120)], 500)
        assert lane.truncated is False
        assert len(lane.annotations) == 120
        assert lane.density == []
        assert lane.count == 120

    def test_annotations_are_sorted_by_start(self) -> None:
        lane = _lane("played_in:outgoing", "Played in", [_event(5), _event(1), _event(3)], 500)
        assert [a.start for a in lane.annotations] == sorted(a.start for a in lane.annotations)

    def test_an_overflowing_lane_reports_its_real_count(self) -> None:
        lane = _lane("played_in:outgoing", "Played in", [_event(i) for i in range(900)], 100)
        assert lane.truncated is True
        assert lane.count == 900
        assert len(lane.annotations) == 100
        assert len(lane.density) == DENSITY_BUCKETS
        assert sum(bucket.count for bucket in lane.density) == 900

    def test_spans_survive_the_cap_ahead_of_events(self) -> None:
        # A handful of bars carry the shape of a career. Dropping them to keep
        # the hundredth tick mark would lose what the timeline is for.
        annotations = [_span(i) for i in range(3)] + [_event(i) for i in range(400)]
        lane = _lane("played_in:outgoing", "Played in", annotations, 50)
        assert sum(1 for a in lane.annotations if a.kind == "span") == 3
        assert len(lane.annotations) == 50

    def test_the_kept_sample_spans_the_whole_range(self) -> None:
        # Keeping a prefix would show the first thirty games and claim the rest
        # of the decade was empty.
        events = [_event(i) for i in range(1000)]
        lane = _lane("played_in:outgoing", "Played in", events, 50)
        assert lane.annotations[0].start == events[0].start
        assert lane.annotations[-1].start >= events[-50].start


class TestEvenlySampled:
    def test_keeping_none_returns_nothing(self) -> None:
        assert _evenly_sampled([_event(0), _event(1)], 0) == []

    def test_a_short_list_survives_whole(self) -> None:
        events = [_event(0), _event(1)]
        assert _evenly_sampled(events, 10) == events

    def test_the_sample_never_runs_past_the_end(self) -> None:
        events = [_event(i) for i in range(37)]
        sampled = _evenly_sampled(events, 11)
        assert len(sampled) == 11
        assert all(item in events for item in sampled)


class TestDensity:
    def test_a_degenerate_range_collapses_to_one_bucket(self) -> None:
        stamp = datetime(2025, 1, 1)
        annotations = [
            TimelineAnnotation(
                id=str(index),
                kind="event",
                label="x",
                relationship_type="played_in",
                relationship_label="Played in",
                direction="outgoing",
                target_entity_id=None,
                target_entity_type=None,
                start=stamp,
                end=stamp,
                open_start=False,
                open_end=False,
            )
            for index in range(5)
        ]
        buckets = _density(annotations)
        assert len(buckets) == 1
        assert buckets[0].count == 5

    def test_every_annotation_lands_in_exactly_one_bucket(self) -> None:
        annotations = [_event(index) for index in range(500)]
        buckets = _density(annotations)
        assert len(buckets) == DENSITY_BUCKETS
        assert sum(bucket.count for bucket in buckets) == 500

    def test_buckets_are_contiguous_and_ordered(self) -> None:
        buckets = _density([_event(index) for index in range(500)])
        for earlier, later in zip(buckets, buckets[1:]):
            assert earlier.end == later.start


class TestHumanizeRelationshipType:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("plays_for", "Plays for"),
            ("played-in", "Played in"),
            ("MEMBER_OF", "MEMBER OF"),
            ("", "Related to"),
            ("   ", "Related to"),
        ],
    )
    def test_types_read_as_product_language(self, raw: str, expected: str) -> None:
        assert humanize_relationship_type(raw) == expected
