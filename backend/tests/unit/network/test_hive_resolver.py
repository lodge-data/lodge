from __future__ import annotations

import json
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from backend.modules.ontology.hive.resolver import (
    Belief,
    Detection,
    HiveResolver,
)

FIXTURE = Path(__file__).parents[2] / "integration" / "network" / "hive_real_observations.json"


def _detection(**overrides) -> Detection:
    base = {
        "observer": "cam-a",
        "local_id": "cam-a/t/1",
        "object_class": "cup",
        "x": 100.0,
        "y": 100.0,
        "confidence": 0.5,
        "observed_at": datetime(2026, 8, 19, 12, 0, tzinfo=timezone.utc),
        "extent": 100.0,
    }
    base.update(overrides)
    return Detection(**base)


def test_a_continuing_tracklet_costs_no_decision() -> None:
    """The common case must be free, or 3 Hz per camera is unaffordable."""

    resolver = HiveResolver()
    first = resolver.resolve(_detection())
    second = resolver.resolve(
        _detection(x=104.0, observed_at=_detection().observed_at + timedelta(seconds=1))
    )

    assert first.is_new is True
    assert second.is_new is False
    assert second.entity_key == first.entity_key
    assert second.reason == "tracklet continued"


def test_a_late_tracklet_observation_does_not_rewind_current_belief() -> None:
    """Arrival order must not replace event-time truth with older state."""

    resolver = HiveResolver(max_extents_per_s=1.0)
    first = resolver.resolve(_detection())
    current_at = _detection().observed_at + timedelta(seconds=10)
    resolver.resolve(_detection(x=200.0, observed_at=current_at))

    late = resolver.resolve(
        _detection(x=20.0, observed_at=_detection().observed_at + timedelta(seconds=5))
    )

    belief = resolver.beliefs[first.entity_key]
    assert late.entity_key == first.entity_key
    assert late.reason == "late tracklet observation; current belief unchanged"
    assert belief.last_seen == current_at
    assert belief.x == 200.0
    assert belief.observations == 3


def test_late_evidence_does_not_corrupt_the_next_motion_check() -> None:
    resolver = HiveResolver(max_extents_per_s=1.0)
    first = resolver.resolve(_detection())
    resolver.resolve(
        _detection(x=200.0, observed_at=_detection().observed_at + timedelta(seconds=10))
    )
    resolver.resolve(
        _detection(x=20.0, observed_at=_detection().observed_at + timedelta(seconds=5))
    )

    next_observation = resolver.resolve(
        _detection(x=210.0, observed_at=_detection().observed_at + timedelta(seconds=11))
    )

    assert next_observation.entity_key == first.entity_key
    assert next_observation.reason == "tracklet continued"


def test_an_implausible_jump_forces_a_new_decision() -> None:
    """A tracker that swaps two objects keeps the id but changes the physics.

    Trusting the edge's id through a jump is how one object silently becomes
    another, taking every downstream consumer with it.
    """

    # One object-extent per second: a tight budget, so an obvious jump ruptures.
    resolver = HiveResolver(max_extents_per_s=1.0)
    first = resolver.resolve(_detection())
    jumped = resolver.resolve(
        _detection(x=900.0, observed_at=_detection().observed_at + timedelta(seconds=1))
    )

    assert jumped.entity_key != first.entity_key
    assert "jumped" in jumped.reason


def test_a_class_change_under_a_stable_id_forces_a_new_decision() -> None:
    resolver = HiveResolver()
    first = resolver.resolve(_detection())
    changed = resolver.resolve(
        _detection(
            object_class="bottle",
            observed_at=_detection().observed_at + timedelta(seconds=1),
        )
    )

    assert changed.entity_key != first.entity_key
    assert "class changed" in changed.reason


def test_a_reappearing_object_reattaches_instead_of_duplicating() -> None:
    """Brief occlusion is the normal case, not an exception.

    Someone walks in front of the shelf, the tracklet dies, and a new one is
    born a second later. Without re-attachment the ontology accretes a new mug
    every time anybody crosses the room.
    """

    resolver = HiveResolver()
    first = resolver.resolve(_detection())
    later = _detection().observed_at + timedelta(seconds=2)
    reappeared = resolver.resolve(_detection(local_id="cam-a/t/9", x=112.0, observed_at=later))

    assert reappeared.entity_key == first.entity_key
    assert reappeared.is_new is False
    assert "re-attached" in reappeared.reason


def test_two_observers_are_not_merged_on_pixel_coincidence() -> None:
    """Different cameras have unrelated coordinate frames.

    Camera A's (100, 100) and camera B's (100, 100) are not evidence of
    anything. Merging here would be a confident, invisible lie; two entities is
    a visible, fixable error. With no appearance judge configured, the resolver
    must take the visible error.
    """

    resolver = HiveResolver()
    a = resolver.resolve(_detection(observer="cam-a", local_id="cam-a/t/1"))
    b = resolver.resolve(_detection(observer="cam-b", local_id="cam-b/t/1"))

    assert a.entity_key != b.entity_key
    assert b.is_new is True


def test_an_appearance_judge_can_merge_across_observers() -> None:
    """The seam a multimodal model plugs into."""

    class AlwaysSame:
        def same_object(self, left: Detection, right: Belief) -> bool:
            return True

    resolver = HiveResolver(judge=AlwaysSame())
    a = resolver.resolve(_detection(observer="cam-a", local_id="cam-a/t/1"))
    b = resolver.resolve(_detection(observer="cam-b", local_id="cam-b/t/1"))

    assert b.entity_key == a.entity_key
    assert "appearance judge" in b.reason


def test_an_appearance_judge_cannot_arbitrarily_choose_between_matches() -> None:
    class AlwaysSame:
        def same_object(self, left: Detection, right: Belief) -> bool:
            return True

    resolver = HiveResolver(judge=AlwaysSame())
    resolver.remember(
        [
            Belief("cup-1", "cup", "cam-a", 10, 10, _detection().observed_at),
            Belief("cup-2", "cup", "cam-b", 20, 20, _detection().observed_at),
        ]
    )

    ambiguous = resolver.resolve(_detection(observer="cam-c", local_id="cam-c/t/1"))

    assert ambiguous.is_new is True
    assert ambiguous.entity_key == "cup-3"
    assert "appearance judge matched multiple candidates" in ambiguous.reason


def test_real_capture_resolves_to_the_objects_actually_present() -> None:
    """Replay the real two-camera capture.

    201 observations collapse to one entity per real object per camera: a
    bottle, a person and a chair on the MacBook; a mug and a chair on the Linux
    webcam. The two chairs stay separate because no appearance judge is
    configured, and cross-observer merging is never done on pixel geometry.

    The person is the interesting one. The detector emitted two overlapping
    `person` tracklets 274px apart, both with boxes nearly the height of the
    frame -- boxes that size at that separation overlap heavily, which is the
    signature of one person detected twice rather than two people. The
    stationary-overlap rule merges them. An appearance judge would be the
    principled arbiter; geometry alone gets this one right for the right reason.
    """

    rows = json.loads(FIXTURE.read_text())
    resolver = HiveResolver()
    keys = []
    for row in rows:
        keys.append(
            resolver.resolve(
                Detection(
                    observer=row["observer"],
                    local_id=row["local_id"],
                    object_class=row["class"],
                    x=row["center"][0],
                    y=row["center"][1],
                    confidence=row["confidence"],
                    observed_at=datetime.fromisoformat(row["captured_at"]),
                    extent=math.sqrt(row["area"]),
                )
            ).entity_key
        )

    assert len(rows) > 150, "fixture should be the full capture"
    assert len(set(keys)) == 5, (
        f"expected one entity per real object per camera, got {sorted(set(keys))}"
    )
    # The classes actually present, and nothing invented.
    assert {key.rsplit("-", 1)[0] for key in set(keys)} == {
        "bottle",
        "person",
        "chair",
        "cup",
    }
    # The point: two orders of magnitude fewer entities than observations.
    assert len(set(keys)) < len(rows) / 20


def test_remembering_prior_beliefs_prevents_restart_duplication() -> None:
    """A restarted bridge must continue the world, not re-mint it.

    Belief state is in memory. Without recovery, restarting takes a project
    from five objects to seven without anything new entering the room --
    observed directly before this existed. Over a year of restarts the ontology
    would fill with duplicates of the same physical objects.
    """

    first = HiveResolver()
    original = first.resolve(_detection())

    # A new process, with only what the ontology already knew.
    restarted = HiveResolver()
    assert restarted.remember(first.beliefs.values()) == 1

    seen_again = restarted.resolve(
        _detection(
            local_id="cam-a/t/44",
            x=108.0,
            observed_at=_detection().observed_at + timedelta(seconds=3),
        )
    )

    assert seen_again.entity_key == original.entity_key
    assert seen_again.is_new is False


def test_remembering_tracklet_bindings_prevents_nearby_objects_swapping() -> None:
    first = HiveResolver()
    left = first.resolve(_detection(local_id="cam-a/left", x=100.0))
    right = first.resolve(_detection(local_id="cam-a/right", x=260.0))
    assert left.entity_key != right.entity_key

    restarted = HiveResolver()
    restarted.remember(first.beliefs.values())

    # The left tracklet now sits closer to the other cup. Source continuity is
    # stronger evidence than nearest-neighbour geometry until a rupture occurs.
    continued = restarted.resolve(
        _detection(
            local_id="cam-a/left",
            x=200.0,
            observed_at=_detection().observed_at + timedelta(seconds=1),
        )
    )

    assert continued.entity_key == left.entity_key


def test_conflicting_recovered_tracklets_fail_without_partial_resolver_state() -> None:
    observed_at = _detection().observed_at
    shared_tracklet = {("cam-a", "cam-a/shared")}
    beliefs = [
        Belief("cup-1", "cup", "cam-a", 100, 100, observed_at, tracklets=shared_tracklet),
        Belief("cup-2", "cup", "cam-a", 200, 100, observed_at, tracklets=shared_tracklet),
    ]
    resolver = HiveResolver()

    with pytest.raises(ValueError, match="cannot seed multiple physical identities"):
        resolver.remember(beliefs)

    assert resolver.beliefs == {}


def test_recovered_keys_do_not_collide_with_new_ones() -> None:
    """Minting must resume past the highest known key, not restart at one."""

    first = HiveResolver()
    first.resolve(_detection())
    first.resolve(_detection(observer="cam-b", local_id="cam-b/t/1"))

    restarted = HiveResolver()
    restarted.remember(first.beliefs.values())
    fresh = restarted.resolve(_detection(object_class="laptop", local_id="cam-a/t/77"))

    assert fresh.entity_key not in first.beliefs
    assert fresh.is_new is True


class TestPlaceSeparatesGeometry:
    """A camera that moved rooms must not re-attach to the old room's objects.

    Observed for real: a laptop recorded a dark chair at (428, 829) in one
    apartment, then hours later recorded a different black chair at (441, 812)
    in another. Same observer, same class, near-identical pixel position, so the
    stationary rule read it as "still where I left it" and merged two distinct
    physical chairs into one entity whose media then showed both.
    """

    def _detection(self, place, x=430.0, y=820.0, local_id="t/1", at=None):
        return Detection(
            observer="mac-builtin",
            local_id=local_id,
            object_class="chair",
            x=x,
            y=y,
            confidence=0.4,
            observed_at=at or datetime(2026, 8, 19, 23, 9, tzinfo=timezone.utc),
            extent=120.0,
            place=place,
        )

    def test_the_same_spot_in_another_place_is_another_object(self):
        resolver = HiveResolver()
        first = resolver.resolve(self._detection("old apartment"))
        second = resolver.resolve(
            self._detection(
                "new apartment",
                x=441.0,
                y=812.0,
                local_id="t/14",
                at=datetime(2026, 8, 20, 2, 29, tzinfo=timezone.utc),
            )
        )
        assert second.is_new, (
            "a different room produced the same entity as the old one: "
            f"{second.entity_key} == {first.entity_key}"
        )
        assert second.entity_key != first.entity_key

    def test_the_same_spot_in_the_same_place_is_still_the_same_object(self):
        # The guard must not cost the behaviour it exists alongside: an object
        # left where it was is still that object.
        resolver = HiveResolver()
        first = resolver.resolve(self._detection("office"))
        second = resolver.resolve(
            self._detection(
                "office",
                x=433.0,
                y=822.0,
                local_id="t/9",
                at=datetime(2026, 8, 19, 23, 40, tzinfo=timezone.utc),
            )
        )
        assert not second.is_new
        assert second.entity_key == first.entity_key

    def test_an_unreported_place_stays_permissive(self):
        # Most deployments never set it. Treating unset as a mismatch would
        # mint a new object per sighting, which is worse than the over-merge
        # the guard prevents.
        resolver = HiveResolver()
        first = resolver.resolve(self._detection(None))
        second = resolver.resolve(
            self._detection(
                None,
                x=433.0,
                y=822.0,
                local_id="t/9",
                at=datetime(2026, 8, 19, 23, 40, tzinfo=timezone.utc),
            )
        )
        assert not second.is_new
        assert second.entity_key == first.entity_key

    def test_place_comparison_ignores_case_and_padding(self):
        resolver = HiveResolver()
        first = resolver.resolve(self._detection("Office"))
        second = resolver.resolve(
            self._detection(
                "  office  ",
                x=433.0,
                y=822.0,
                local_id="t/9",
                at=datetime(2026, 8, 19, 23, 40, tzinfo=timezone.utc),
            )
        )
        assert second.entity_key == first.entity_key
