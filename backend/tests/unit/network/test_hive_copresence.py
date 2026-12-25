from __future__ import annotations

from datetime import datetime, timedelta, timezone

from backend.modules.ontology.hive.copresence import (
    CoPresenceTracker,
    DevicePresence,
    PersonPresence,
)

T0 = datetime(2026, 8, 20, 12, 0, tzinfo=timezone.utc)


def person(*, at: int = 0, place: str = "bedroom") -> PersonPresence:
    return PersonPresence(
        entity_key="person-1",
        observer="bedroom-camera",
        place=place,
        observed_at=T0 + timedelta(seconds=at),
        confidence=0.82,
    )


def device(*, at: int = 0, place: str = "bedroom", present: bool = True) -> DevicePresence:
    return DevicePresence(
        device_key="mark-phone",
        observer="bedroom-ble",
        place=place,
        observed_at=T0 + timedelta(seconds=at),
        present=present,
        rssi=-55 if present else None,
    )


def test_two_modalities_in_one_place_open_a_window() -> None:
    tracker = CoPresenceTracker(max_skew_seconds=15)
    tracker.observe_person(person())
    tracker.observe_device(device(at=3))
    assert len(tracker.open) == 1
    window = next(iter(tracker.open.values()))
    assert window.first_seen == T0 + timedelta(seconds=3)
    assert window.camera_confidence == 0.82


def test_same_time_in_different_places_does_not_claim_copresence() -> None:
    tracker = CoPresenceTracker(max_skew_seconds=15)
    tracker.observe_person(person(place="office"))
    tracker.observe_device(device(place="bedroom"))
    assert tracker.open == {}


def test_device_absence_closes_the_window_at_last_corroboration() -> None:
    tracker = CoPresenceTracker(max_skew_seconds=15)
    tracker.observe_person(person())
    tracker.observe_device(device(at=3))
    tracker.observe_device(device(at=5, present=False))
    assert tracker.open == {}
    closed = tracker.drain_closed()
    assert len(closed) == 1
    assert closed[0].first_seen == T0 + timedelta(seconds=3)
    assert closed[0].last_seen == T0 + timedelta(seconds=3)


def test_stale_modalities_close_instead_of_staying_present_forever() -> None:
    tracker = CoPresenceTracker(max_skew_seconds=15)
    tracker.observe_person(person())
    tracker.observe_device(device())
    tracker.expire(T0 + timedelta(seconds=16))
    assert tracker.open == {}
    assert len(tracker.drain_closed()) == 1


def test_old_out_of_order_absence_cannot_close_newer_presence() -> None:
    tracker = CoPresenceTracker(max_skew_seconds=15)
    tracker.observe_person(person(at=10))
    tracker.observe_device(device(at=10))
    tracker.observe_device(device(at=5, present=False))
    assert len(tracker.open) == 1
