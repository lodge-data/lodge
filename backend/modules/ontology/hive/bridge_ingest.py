"""Translate validated Hive payloads into existing ontology records."""

from __future__ import annotations

import uuid
from datetime import datetime

from backend.modules.ontology.hive.ble_presence import BLEPresenceObservation
from backend.modules.ontology.hive.bridge_protocol import parse_ble_scan, parse_camera_frame
from backend.modules.ontology.hive.copresence import (
    CoPresenceTracker,
    DevicePresence,
    PersonPresence,
)
from backend.modules.ontology.hive.covisibility import CoVisibilityWindow, track_covisibility
from backend.modules.ontology.hive.observations import HiveObservation
from backend.modules.ontology.hive.resolver import HiveResolver
from backend.modules.ontology.hive.sensors import SensorHeartbeat


def handle_camera_payload(
    payload: dict,
    *,
    source_message_id: uuid.UUID | None = None,
    resolver: HiveResolver,
    pending: list[HiveObservation],
    heartbeats: dict[tuple[str, datetime], SensorHeartbeat],
    open_windows: dict[tuple[str, str, str], list[datetime]],
    closed_windows: list[CoVisibilityWindow],
    copresence: CoPresenceTracker,
    stats: dict[str, int],
) -> bool:
    """Return whether the authenticated payload produced a valid report."""

    frame = parse_camera_frame(payload)
    if frame is None:
        return False

    present: list[tuple[str, datetime]] = []
    for parsed in frame.detections:
        detection = parsed.detection
        resolution = resolver.resolve(detection)
        present.append((resolution.entity_key, detection.observed_at))
        stats["observations"] += 1
        if resolution.is_new:
            stats["new_entities"] += 1
            print(f"  new object {resolution.entity_key}: {resolution.reason}")
        observation_context = {
            key: value for key, value in parsed.context.items() if not key.startswith("sensor_")
        }
        pending.append(
            HiveObservation(
                entity_key=resolution.entity_key,
                observer=detection.observer,
                observed_at=detection.observed_at,
                object_class=detection.object_class,
                x=detection.x,
                y=detection.y,
                confidence=detection.confidence,
                local_id=detection.local_id,
                label=detection.object_class,
                crop_jpeg_b64=detection.crop_jpeg_b64,
                resolution_reason=resolution.reason,
                resolution_is_new=resolution.is_new,
                extent_px=detection.extent,
                source_message_id=source_message_id,
                **observation_context,
            )
        )
        place = parsed.context.get("place")
        if detection.object_class == "person" and isinstance(place, str) and place:
            copresence.observe_person(
                PersonPresence(
                    entity_key=resolution.entity_key,
                    observer=detection.observer,
                    place=place,
                    observed_at=detection.observed_at,
                    confidence=detection.confidence,
                )
            )

    context = frame.context
    heartbeats[(frame.observer, frame.observed_at)] = SensorHeartbeat(
        observer=frame.observer,
        reported_at=frame.observed_at,
        place=context.get("place"),
        device=context.get("device"),
        detector=context.get("detector"),
        latitude=context.get("latitude"),
        longitude=context.get("longitude"),
        frame_width=context.get("frame_width"),
        frame_height=context.get("frame_height"),
        brightness=context.get("brightness"),
        tracked_objects=len(present),
        spatial_frame_entity_id=context.get("sensor_spatial_frame_entity_id"),
        local_x_m=context.get("sensor_local_x_m"),
        local_y_m=context.get("sensor_local_y_m"),
        local_z_m=context.get("sensor_local_z_m"),
        outbox_pending=context.get("sensor_outbox_pending"),
        outbox_oldest_age_seconds=context.get("sensor_outbox_oldest_age_seconds"),
        broker_connected=context.get("sensor_broker_connected"),
        source_message_id=source_message_id or frame.source_message_id,
    )
    if payload.get("relationships"):
        track_covisibility(open_windows, closed_windows, frame.observer, present)
    return True


def handle_ble_payload(
    payload: dict,
    *,
    allowed_ble_keys: frozenset[str],
    pending: list[BLEPresenceObservation],
    heartbeats: dict[tuple[str, datetime], SensorHeartbeat],
    copresence: CoPresenceTracker,
    stats: dict[str, int],
) -> bool:
    """Return whether the authenticated payload produced a valid scan."""

    scan = parse_ble_scan(payload, allowed_device_keys=allowed_ble_keys)
    if scan is None:
        return False
    pending.extend(scan.observations)
    stats["ble_observations"] += len(scan.observations)
    for observation in scan.observations:
        if observation.place:
            copresence.observe_device(
                DevicePresence(
                    device_key=observation.device_key,
                    observer=observation.observer,
                    place=observation.place,
                    observed_at=observation.observed_at,
                    present=observation.present,
                    rssi=observation.rssi,
                )
            )
    heartbeats[(scan.observer, scan.observed_at)] = SensorHeartbeat(
        observer=scan.observer,
        reported_at=scan.observed_at,
        place=scan.place,
        device=scan.scanner_device,
        detector="bleak",
        tracked_objects=sum(1 for row in scan.observations if row.present),
        outbox_pending=scan.outbox_pending,
        outbox_oldest_age_seconds=scan.outbox_oldest_age_seconds,
        broker_connected=scan.broker_connected,
        source_message_id=scan.source_message_id,
    )
    return True


__all__ = ["handle_ble_payload", "handle_camera_payload"]
