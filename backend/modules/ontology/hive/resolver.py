"""Decide which observations refer to the same physical object.

The edge reports continuity within one camera's view and nothing more. Turning
those private tracklets into shared identity is this module's job, and it is
the hard half of the whole system: without it, ten observers produce ten
private worlds that cannot be coordinated against.

Resolution is triggered by discontinuity rather than run per frame. While a
tracklet continues smoothly, the cheap assumption holds and costs nothing. It
is when that assumption *breaks* that a decision is required:

* a tracklet appears that was not there before
* a tracklet's position jumps further than the object could plausibly have moved
* a tracklet's class changes underneath a stable id

That is what makes this affordable at 3 Hz per camera. Almost every frame is a
continuation; only the ruptures reach the matcher.

**What this deliberately does not do.** Two cameras report pixel coordinates in
their own frames. Camera A's (320, 240) and camera B's (500, 100) may be the
same mug or two different mugs, and no amount of arithmetic on those numbers can
tell you which, because the frames are unrelated. So cross-observer matching is
*not* attempted geometrically. It is delegated to an appearance judge, and when
no judge is configured the resolver keeps them separate rather than guessing.

Keeping them separate is the honest failure: two entities where there should be
one is a visible, fixable error. Merging on a coincidence of pixel coordinates
would produce a confident, invisible lie, and every consumer downstream would
inherit it.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Callable, Iterable, Protocol

# How far an object may plausibly move, measured in its own apparent size per
# second, before we stop believing it is the same thing.
#
# Measured in object-extents rather than pixels because pixels-per-second is not
# scale invariant: a person a metre from a 1080p camera crosses 400px in under
# half a second, while a mug on a shelf never does. A single pixel threshold
# either splits people or merges mugs. Real footage made this concrete -- a
# person moving 175px in 0.40s was split into two entities by a 400px/s limit.
#
# Generous by design: a missed merge is a duplicate entity, which is visible and
# repairable, while a wrong merge silently fuses two objects and is not.
DEFAULT_MAX_EXTENTS_PER_S = 3.0

# Fallback apparent size when an observer reports no extent, so the budget stays
# finite rather than collapsing to zero and splitting everything.
DEFAULT_EXTENT_PX = 120.0

# Past this, a tracklet is treated as gone rather than briefly occluded. This
# governs CONTINUATION only, never whether an object still exists.
DEFAULT_STALE_AFTER = timedelta(seconds=20)

# How much of an object's own size a new detection may sit within and still be
# considered the same, stationary object -- at any age. The honest limitation:
# two different mugs left in the same spot on different days will merge. That is
# what the appearance judge is for, and it is a far better failure than minting
# a new mug every time the process restarts.
DEFAULT_STATIONARY_OVERLAP = 1.0


def _same_place(left: str | None, right: str | None) -> bool:
    """Whether two sightings can be compared geometrically.

    An unknown place stays permissive on purpose. Most deployments will not set
    it, and treating "unset" as a mismatch would stop the resolver re-attaching
    anything at all -- turning a missing field into a flood of duplicate
    objects, which is a worse failure than the over-merge this prevents.
    """

    if left is None or right is None:
        return True
    return left.strip().lower() == right.strip().lower()


@dataclass(frozen=True)
class Detection:
    """One edge report, before identity is known."""

    observer: str
    local_id: str
    object_class: str
    x: float
    y: float
    confidence: float
    observed_at: datetime
    # Apparent size in pixels (bounding box diagonal or sqrt of area). Sets the
    # motion budget, so a close object is allowed to move faster on screen.
    extent: float = DEFAULT_EXTENT_PX
    crop_jpeg_b64: str | None = None
    # Where the sensor was standing. Geometry is only meaningful within one
    # place: the same camera carried to another room reports the same pixel
    # coordinates for a completely different scene.
    place: str | None = None


@dataclass
class Belief:
    """What the resolver currently believes about one object."""

    entity_key: str
    object_class: str
    observer: str
    x: float
    y: float
    last_seen: datetime
    extent: float = DEFAULT_EXTENT_PX
    observations: int = 1
    place: str | None = None
    # Source-local identities that were still active when this belief was
    # persisted. They are evidence for continuity, not canonical identities:
    # a rupture removes the binding and forces a fresh decision.
    tracklets: set[tuple[str, str]] = field(default_factory=set)


class AppearanceJudge(Protocol):
    """Decides whether two observations show the same object.

    The seam for a multimodal model. It is given crops and asked a categorical
    question, never a score, so its answer can be recorded as evidence rather
    than as a threshold nobody can defend later.
    """

    def same_object(self, left: Detection, right: Belief) -> bool: ...


@dataclass
class Resolution:
    """One decision, with the reason it was made."""

    entity_key: str
    reason: str
    is_new: bool


@dataclass
class HiveResolver:
    """Assigns a stable entity_key to each incoming detection."""

    max_extents_per_s: float = DEFAULT_MAX_EXTENTS_PER_S
    stale_after: timedelta = DEFAULT_STALE_AFTER
    stationary_overlap: float = DEFAULT_STATIONARY_OVERLAP
    judge: AppearanceJudge | None = None
    key_factory: Callable[[Detection, int], str] | None = None

    _beliefs: dict[str, Belief] = field(default_factory=dict)
    _tracklets: dict[tuple[str, str], str] = field(default_factory=dict)
    _counter: int = 0

    def resolve(self, detection: Detection) -> Resolution:
        tracklet = (detection.observer, detection.local_id)
        known_key = self._tracklets.get(tracklet)

        if known_key is not None:
            belief = self._beliefs.get(known_key)
            if (
                belief is not None
                and belief.object_class == detection.object_class
                and detection.observed_at < belief.last_seen
            ):
                # Transport order is not event-time order. A delayed report is
                # still evidence for this tracklet, but it must not rewind the
                # current belief and corrupt the next motion decision.
                self._absorb(known_key, detection)
                return Resolution(
                    known_key,
                    "late tracklet observation; current belief unchanged",
                    is_new=False,
                )
            rupture = self._discontinuity(belief, detection)
            if rupture is None:
                self._absorb(known_key, detection)
                return Resolution(known_key, "tracklet continued", is_new=False)
            # The edge still calls this tracklet N, but it no longer behaves
            # like the thing we were following. Re-decide rather than trusting
            # the id: this is how a tracker that swaps two objects gets caught.
            self._unbind_tracklet(tracklet, known_key)
            return self._decide(detection, rupture)

        return self._decide(detection, "new tracklet")

    def _discontinuity(self, belief: Belief | None, detection: Detection) -> str | None:
        if belief is None:
            return "belief missing"
        if belief.object_class != detection.object_class:
            return f"class changed {belief.object_class} -> {detection.object_class}"
        elapsed = (detection.observed_at - belief.last_seen).total_seconds()
        if elapsed > self.stale_after.total_seconds():
            return f"stale by {elapsed:.1f}s"
        distance = math.dist((belief.x, belief.y), (detection.x, detection.y))
        # A zero or negative interval means two observers reported the same
        # instant; treat any movement as implausible rather than dividing by it.
        budget = self._budget(belief.extent, detection.extent, elapsed)
        if distance > budget:
            return f"jumped {distance:.0f}px in {elapsed:.2f}s"
        return None

    def _budget(self, left_extent: float, right_extent: float, elapsed: float) -> float:
        """Motion allowance, scaled by how large the object appears."""

        # The larger of the two extents: an object entering the frame is often
        # clipped, and the smaller box would understate how close it is.
        extent = max(left_extent, right_extent, 1.0)
        # A zero or negative interval means two observers reported the same
        # instant; treat any movement as implausible rather than dividing by it.
        return self.max_extents_per_s * extent * max(elapsed, 1e-3)

    def _decide(self, detection: Detection, reason: str) -> Resolution:
        # Deliberately NOT filtered by staleness. Staleness governs whether a
        # tracklet may CONTINUE; it must not govern whether an object still
        # exists. A mug on a shelf is still that mug an hour later, and
        # excluding old beliefs here made recovery useless -- the bridge loaded
        # seven known objects and then created new ones for all of them,
        # because every recovered belief was instantly "stale".
        candidates = [
            belief
            for belief in self._beliefs.values()
            if belief.object_class == detection.object_class
        ]

        # Same-frame candidates can be judged geometrically because they share a
        # coordinate system. Anything from another observer cannot, and neither
        # can anything from another PLACE: one laptop carried to a new room
        # reports the same observer and the same pixel grid for a scene with
        # nothing in common. Without this, a chair at (428, 829) in the old
        # apartment absorbs a different chair at (441, 812) in the new one,
        # because the stationary rule reads it as "still where I left it".
        same_frame = [
            belief
            for belief in candidates
            if belief.observer == detection.observer and _same_place(belief.place, detection.place)
        ]
        reachable = sorted(
            (
                (math.dist((belief.x, belief.y), (detection.x, detection.y)), belief)
                for belief in same_frame
            ),
            key=lambda pair: pair[0],
        )
        for distance, belief in reachable:
            elapsed = (detection.observed_at - belief.last_seen).total_seconds()
            moved = self._budget(belief.extent, detection.extent, elapsed)
            # Two ways to be the same object. Either it could have travelled
            # here in the time available, or it simply has not moved: a new
            # detection overlapping the last known position of a same-class
            # object is that object, however long ago it was last seen. The
            # second rule is what makes "it is where I left it" work.
            stationary = max(belief.extent, detection.extent) * self.stationary_overlap
            if distance <= moved:
                why = f"re-attached within {distance:.0f}px"
            elif distance <= stationary:
                why = f"stationary at last known position ({distance:.0f}px)"
            else:
                continue
            self._absorb(belief.entity_key, detection, tracklet_of=detection)
            return Resolution(belief.entity_key, f"{reason}; {why}", is_new=False)

        if self.judge is not None:
            cross = [belief for belief in candidates if belief.observer != detection.observer]
            matches: list[Belief] = []
            for belief in cross:
                if self.judge.same_object(detection, belief):
                    matches.append(belief)
                    if len(matches) == 2:
                        break
            if len(matches) == 1:
                belief = matches[0]
                self._absorb(belief.entity_key, detection, tracklet_of=detection)
                return Resolution(
                    belief.entity_key,
                    f"{reason}; appearance judge merged across observers",
                    is_new=False,
                )
            if len(matches) > 1:
                reason = f"{reason}; appearance judge matched multiple candidates"

        return self._create(detection, reason)

    def _create(self, detection: Detection, reason: str) -> Resolution:
        self._counter += 1
        key = (
            self.key_factory(detection, self._counter)
            if self.key_factory
            else f"{detection.object_class}-{self._counter}"
        )
        tracklet = (detection.observer, detection.local_id)
        self._beliefs[key] = Belief(
            entity_key=key,
            object_class=detection.object_class,
            observer=detection.observer,
            x=detection.x,
            y=detection.y,
            last_seen=detection.observed_at,
            extent=detection.extent,
            place=detection.place,
            tracklets={tracklet},
        )
        self._tracklets[tracklet] = key
        return Resolution(key, f"{reason}; no candidate matched", is_new=True)

    def _absorb(self, key: str, detection: Detection, tracklet_of: Detection | None = None) -> None:
        belief = self._beliefs.get(key)
        if belief is None:
            return
        belief.observations += 1
        if detection.observed_at < belief.last_seen:
            return
        belief.x = detection.x
        belief.y = detection.y
        belief.extent = detection.extent
        belief.last_seen = detection.observed_at
        belief.observer = detection.observer
        # Follow the object to wherever it was last seen, so a later sighting
        # in the new place is judged against the new place.
        if detection.place is not None:
            belief.place = detection.place
        if tracklet_of is not None:
            tracklet = (tracklet_of.observer, tracklet_of.local_id)
            prior_key = self._tracklets.get(tracklet)
            if prior_key is not None and prior_key != key:
                self._unbind_tracklet(tracklet, prior_key)
            self._tracklets[tracklet] = key
            belief.tracklets.add(tracklet)

    def _unbind_tracklet(self, tracklet: tuple[str, str], entity_key: str) -> None:
        self._tracklets.pop(tracklet, None)
        belief = self._beliefs.get(entity_key)
        if belief is not None:
            belief.tracklets.discard(tracklet)

    def remember(self, beliefs: Iterable[Belief]) -> int:
        """Seed prior beliefs, so a restart does not re-mint the world.

        Belief state is in memory, which means a bridge restart would otherwise
        look at a mug it has been tracking for a week and decide it is new.
        Over a year of restarts the ontology would fill with duplicates of the
        same physical objects.

        Observed directly: restarting the bridge took a project from five
        objects to seven without a single new thing entering the room.

        Prior beliefs are keyed by the identity already in the ontology, so a
        re-attachment reuses that key rather than inventing one, and the highest
        numeric suffix seeds the counter so freshly minted keys cannot collide
        with existing ones.
        """

        incoming = list(beliefs)
        tracklet_owners = dict(self._tracklets)
        for belief in incoming:
            for tracklet in belief.tracklets:
                existing_key = tracklet_owners.get(tracklet)
                if existing_key is not None and existing_key != belief.entity_key:
                    raise ValueError("one source tracklet cannot seed multiple physical identities")
                tracklet_owners[tracklet] = belief.entity_key

        for belief in incoming:
            self._beliefs[belief.entity_key] = belief
            for tracklet in belief.tracklets:
                self._tracklets[tracklet] = belief.entity_key
            suffix = belief.entity_key.rsplit("-", 1)[-1]
            if suffix.isdigit():
                self._counter = max(self._counter, int(suffix))
        return len(incoming)

    @property
    def beliefs(self) -> dict[str, Belief]:
        return dict(self._beliefs)


__all__ = [
    "Detection",
    "Belief",
    "Resolution",
    "HiveResolver",
    "AppearanceJudge",
    "DEFAULT_MAX_EXTENTS_PER_S",
]
