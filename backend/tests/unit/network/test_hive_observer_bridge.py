from __future__ import annotations

import math
import uuid
from datetime import datetime, timezone

import pytest
from edge.hive_message_auth import sign_payload

from backend.modules.ontology.hive.bridge_ingest import handle_ble_payload, handle_camera_payload
from backend.modules.ontology.hive.bridge_protocol import (
    MAX_TRACKLETS_PER_MESSAGE,
    parse_ble_presence,
    parse_ble_scan,
    parse_camera_frame,
    parse_message_identity,
    parse_tracklet_detections,
    verify_observation_payload,
)
from backend.modules.ontology.hive.copresence import CoPresenceTracker
from backend.modules.ontology.hive.resolver import HiveResolver

# Everything here arrives over MQTT from cheap devices on a shared network.
# It is untrusted by construction, and one bad publisher must never be able to
# stop the rest of the mesh reporting.
WHEN = "2026-08-19T12:00:00+00:00"


def _payload(*tracklets, captured_at: str = WHEN, **overrides) -> dict:
    payload = {
        "message_id": "a0000131-0000-4000-8000-000000000131",
        "observer": "cam-a",
        "captured_at": captured_at,
        "tracklets": list(tracklets),
    }
    payload.update(overrides)
    return payload


def _tracklet(**overrides) -> dict:
    base = {
        "local_id": "cam-a/t/1",
        "class": "cup",
        "center": [10.0, 20.0],
        "confidence": 0.5,
        "area": 100.0,
    }
    base.update(overrides)
    return base


def test_a_well_formed_message_yields_a_detection() -> None:
    detections = parse_tracklet_detections(_payload(_tracklet()))
    assert len(detections) == 1
    assert detections[0].detection.object_class == "cup"
    # extent is the side of the box, used as the motion budget
    assert detections[0].detection.extent == pytest.approx(10.0)


def test_message_identity_requires_safe_observer_and_uuid() -> None:
    assert parse_message_identity(_payload()) == (
        "cam-a",
        "a0000131-0000-4000-8000-000000000131",
    )
    assert parse_message_identity(_payload(observer="cam/+")) is None
    assert parse_message_identity(_payload(message_id="not-a-uuid")) is None


def test_bridge_retains_the_identity_decision_with_the_observation() -> None:
    pending = []
    stats = {"observations": 0, "new_entities": 0}
    accepted = handle_camera_payload(
        _payload(_tracklet()),
        resolver=HiveResolver(),
        pending=pending,
        heartbeats={},
        open_windows={},
        closed_windows=[],
        copresence=CoPresenceTracker(max_skew_seconds=15),
        stats=stats,
    )

    assert len(pending) == 1
    assert accepted is True
    assert pending[0].resolution_reason == "new tracklet; no candidate matched"
    assert pending[0].resolution_is_new is True


def test_empty_camera_scene_is_a_sensor_heartbeat_with_transport_evidence() -> None:
    pending = []
    heartbeats = {}
    stats = {"observations": 0, "new_entities": 0}

    accepted = handle_camera_payload(
        _payload(
            place="kitchen",
            brightness=42.5,
            sensor_outbox_pending=7,
            sensor_outbox_oldest_age_seconds=12.25,
            sensor_broker_connected=False,
        ),
        resolver=HiveResolver(),
        pending=pending,
        heartbeats=heartbeats,
        open_windows={},
        closed_windows=[],
        copresence=CoPresenceTracker(max_skew_seconds=15),
        stats=stats,
    )

    assert pending == []
    assert accepted is True
    heartbeat = next(iter(heartbeats.values()))
    assert heartbeat.tracked_objects == 0
    assert heartbeat.brightness == 42.5
    assert heartbeat.outbox_pending == 7
    assert heartbeat.outbox_oldest_age_seconds == 12.25
    assert heartbeat.broker_connected is False


def test_bridge_retains_every_camera_report_within_one_flush_window() -> None:
    heartbeats = {}
    common = {
        "resolver": HiveResolver(),
        "pending": [],
        "heartbeats": heartbeats,
        "open_windows": {},
        "closed_windows": [],
        "copresence": CoPresenceTracker(max_skew_seconds=15),
        "stats": {"observations": 0, "new_entities": 0},
    }

    handle_camera_payload(_payload(captured_at=WHEN), **common)
    handle_camera_payload(_payload(captured_at="2026-08-19T12:00:01+00:00"), **common)

    assert len(heartbeats) == 2


def test_structurally_invalid_camera_payload_is_not_accepted() -> None:
    payload = _payload()
    payload.pop("tracklets")
    heartbeats = {}

    accepted = handle_camera_payload(
        payload,
        resolver=HiveResolver(),
        pending=[],
        heartbeats=heartbeats,
        open_windows={},
        closed_windows=[],
        copresence=CoPresenceTracker(max_skew_seconds=15),
        stats={"observations": 0, "new_entities": 0},
    )

    assert accepted is False
    assert heartbeats == {}


def test_invalid_transport_health_is_discarded_without_losing_camera_heartbeat() -> None:
    frame = parse_camera_frame(
        _payload(
            sensor_outbox_pending=True,
            sensor_outbox_oldest_age_seconds=float("inf"),
            sensor_broker_connected="yes",
        )
    )

    assert frame is not None
    assert frame.context["sensor_outbox_pending"] is None
    assert frame.context["sensor_outbox_oldest_age_seconds"] is None
    assert frame.context["sensor_broker_connected"] is None


def test_calibrated_metric_pose_is_separate_from_pixel_evidence() -> None:
    frame_id = "a0000129-0000-4000-b000-000000000129"
    parsed = parse_tracklet_detections(
        _payload(
            _tracklet(
                position_m=[1.25, -0.5, 0.8],
                dimensions_m=[0.09, 0.09, 0.12],
            ),
            spatial_frame_entity_id=frame_id,
            sensor_position_m=[-2.8, -2.1, 2.25],
        )
    )[0]

    assert parsed.detection.x == 10.0
    assert parsed.context["spatial_frame_entity_id"] == uuid.UUID(frame_id)
    assert [parsed.context[key] for key in ("local_x_m", "local_y_m", "local_z_m")] == [
        1.25,
        -0.5,
        0.8,
    ]
    assert parsed.context["sensor_local_z_m"] == 2.25
    assert [parsed.context[key] for key in ("width_m", "depth_m", "height_m")] == [
        0.09,
        0.09,
        0.12,
    ]


@pytest.mark.parametrize(
    "dimensions",
    ([0.1, 0.1], [0.1, -0.1, 0.2], [0.1, float("inf"), 0.2], "large"),
)
def test_invalid_metric_dimensions_are_discarded_without_losing_the_detection(
    dimensions,
) -> None:
    parsed = parse_tracklet_detections(_payload(_tracklet(dimensions_m=dimensions)))[0]

    assert parsed.context["width_m"] is None
    assert parsed.context["depth_m"] is None
    assert parsed.context["height_m"] is None


@pytest.mark.parametrize(
    "tracklet",
    [
        _tracklet(center=["x", "y"]),
        _tracklet(center=[float("nan"), 1.0]),
        _tracklet(confidence="high"),
        _tracklet(center=[1.0]),
        _tracklet(area=float("inf")),
        "not-even-an-object",
    ],
    ids=["bad-coords", "nan", "bad-confidence", "short-centre", "infinite-area", "not-a-dict"],
)
def test_one_bad_tracklet_is_dropped_rather_than_raising(tracklet) -> None:
    """A raise here would propagate into the MQTT callback and stop ingestion."""

    assert parse_tracklet_detections(_payload(tracklet)) == []


def test_a_bad_timestamp_discards_the_message() -> None:
    assert parse_tracklet_detections(_payload(_tracklet(), captured_at="not-a-time")) == []
    assert parse_tracklet_detections(_payload(_tracklet(), captured_at="2026-08-19T12:00:00")) == []


def test_dictionary_coordinates_do_not_escape_the_untrusted_boundary() -> None:
    assert parse_tracklet_detections(_payload(_tracklet(center={"x": 1, "y": 2}))) == []


def test_object_class_is_constrained_before_it_becomes_identity() -> None:
    """class reaches entity_key, and from there identity and the entity name."""

    injection = "'; drop table entities; --"
    assert parse_tracklet_detections(_payload(_tracklet(**{"class": injection}))) == []
    assert parse_tracklet_detections(_payload(_tracklet(**{"class": "x" * 200}))) == []
    assert parse_tracklet_detections(_payload(_tracklet(**{"class": ""}))) == []
    # A legitimate multi-word COCO label must still pass.
    assert len(parse_tracklet_detections(_payload(_tracklet(**{"class": "cell phone"})))) == 1


def test_an_oversized_crop_is_discarded_but_the_detection_survives() -> None:
    """Position matters more than evidence; losing the crop is the cheap failure."""

    detections = parse_tracklet_detections(_payload(_tracklet(crop_jpeg_b64="A" * 400_000)))
    assert len(detections) == 1
    assert detections[0].detection.crop_jpeg_b64 is None


def test_a_flood_of_tracklets_is_capped() -> None:
    detections = parse_tracklet_detections(_payload(*[_tracklet() for _ in range(500)]))
    assert len(detections) == MAX_TRACKLETS_PER_MESSAGE


def test_identifiers_from_the_network_are_bounded() -> None:
    detections = parse_tracklet_detections(_payload(_tracklet(local_id="z" * 500)))
    assert len(detections[0].detection.local_id) <= 128
    assert math.isfinite(detections[0].detection.x)


def test_a_tracklet_without_source_identity_is_rejected() -> None:
    assert parse_tracklet_detections(_payload(_tracklet(local_id=""))) == []


def _ble_payload(*presences, captured_at: str = WHEN) -> dict:
    return {
        "message_id": "a0000162-0000-4000-8000-000000000162",
        "observer": "bedroom-ble",
        "captured_at": captured_at,
        "place": "bedroom",
        "device": "Mac Bluetooth",
        "presences": list(presences),
    }


def test_ble_payload_accepts_only_an_explicitly_allowed_alias() -> None:
    rows = parse_ble_presence(
        _ble_payload(
            {"device_key": "mark-phone", "label": "Mark's phone", "present": True, "rssi": -54},
            {"device_key": "neighbour", "label": "Unknown", "present": True, "rssi": -40},
        ),
        allowed_device_keys={"mark-phone"},
    )
    assert [(row.device_key, row.present, row.rssi) for row in rows] == [
        ("mark-phone", True, -54.0)
    ]


def test_completed_negative_ble_scan_is_an_explicit_absence() -> None:
    rows = parse_ble_presence(
        _ble_payload(
            {"device_key": "mark-phone", "label": "Mark's phone", "present": False, "rssi": None}
        ),
        allowed_device_keys={"mark-phone"},
    )
    assert len(rows) == 1
    assert rows[0].present is False
    assert rows[0].rssi is None


def test_completed_uncertain_scan_keeps_heartbeat_context_without_presence() -> None:
    scan = parse_ble_scan(_ble_payload(), allowed_device_keys={"mark-phone"})
    assert scan is not None
    assert scan.observations == []
    assert scan.observer == "bedroom-ble"
    assert scan.place == "bedroom"
    assert str(scan.source_message_id) == "a0000162-0000-4000-8000-000000000162"


def test_empty_ble_scan_is_accepted_but_missing_scan_is_not() -> None:
    common = {
        "allowed_ble_keys": frozenset({"mark-phone"}),
        "pending": [],
        "heartbeats": {},
        "copresence": CoPresenceTracker(max_skew_seconds=15),
        "stats": {"ble_observations": 0},
    }

    assert handle_ble_payload(_ble_payload(), **common) is True
    assert len(common["heartbeats"]) == 1
    malformed = _ble_payload()
    malformed.pop("presences")
    assert handle_ble_payload(malformed, **common) is False
    assert len(common["heartbeats"]) == 1


@pytest.mark.parametrize(
    "presence",
    [
        {"device_key": "mark-phone", "label": "Mark's phone", "present": "yes", "rssi": -50},
        {"device_key": "mark-phone", "label": "Mark's phone", "present": True},
        {"device_key": "mark-phone", "label": "Mark's phone", "present": True, "rssi": 200},
        {"device_key": "'; drop", "label": "bad", "present": True, "rssi": -50},
    ],
)
def test_malformed_ble_presence_is_dropped(presence: dict) -> None:
    assert (
        parse_ble_presence(
            _ble_payload(presence), allowed_device_keys={str(presence["device_key"])}
        )
        == []
    )


def test_signed_ble_payload_is_authenticated_inside_the_replay_window() -> None:
    key = b"k" * 32
    signed = sign_payload(_ble_payload(), key)

    assert verify_observation_payload(
        signed,
        signing_key=key,
        max_future_skew_seconds=60,
        now=datetime(2026, 8, 19, 12, 0, 30, tzinfo=timezone.utc),
    )


def test_signed_camera_payload_is_authenticated_and_tampering_is_rejected() -> None:
    key = b"k" * 32
    signed = sign_payload(_payload(_tracklet()), key)
    now = datetime(2026, 8, 19, 12, 0, 30, tzinfo=timezone.utc)

    assert verify_observation_payload(
        signed,
        signing_key=key,
        max_future_skew_seconds=60,
        now=now,
    )

    signed["tracklets"][0]["class"] = "bottle"
    assert not verify_observation_payload(
        signed,
        signing_key=key,
        max_future_skew_seconds=60,
        now=now,
    )


@pytest.mark.parametrize(
    ("captured_at", "now"),
    [
        (WHEN, datetime(2026, 8, 19, 11, 58, tzinfo=timezone.utc)),
        ("2026-08-19T12:00:00", datetime(2026, 8, 19, 12, 0, tzinfo=timezone.utc)),
    ],
    ids=["future", "timezone-missing"],
)
def test_signed_ble_payload_outside_replay_window_is_rejected(
    captured_at: str, now: datetime
) -> None:
    key = b"k" * 32
    signed = sign_payload(_ble_payload(captured_at=captured_at), key)

    assert not verify_observation_payload(
        signed, signing_key=key, max_future_skew_seconds=60, now=now
    )


def test_authenticated_offline_backlog_is_accepted_but_can_be_age_capped() -> None:
    key = b"k" * 32
    signed = sign_payload(_ble_payload(), key)
    now = datetime(2026, 8, 19, 14, 0, tzinfo=timezone.utc)

    assert verify_observation_payload(signed, signing_key=key, max_future_skew_seconds=60, now=now)
    assert not verify_observation_payload(
        signed,
        signing_key=key,
        max_future_skew_seconds=60,
        max_past_age_seconds=3_600,
        now=now,
    )


def test_tampered_ble_payload_is_rejected() -> None:
    key = b"k" * 32
    signed = sign_payload(_ble_payload(), key)
    signed["place"] = "garage"

    assert not verify_observation_payload(
        signed,
        signing_key=key,
        max_future_skew_seconds=60,
        now=datetime(2026, 8, 19, 12, 0, tzinfo=timezone.utc),
    )
