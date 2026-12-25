"""Validation for untrusted Hive MQTT observation payloads."""

from __future__ import annotations

import math
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Collection

from backend.modules.ontology.hive.ble_presence import SAFE_DEVICE_KEY, BLEPresenceObservation
from backend.modules.ontology.hive.resolver import Detection
from edge.hive_message_auth import verify_payload

MAX_TRACKLETS_PER_MESSAGE = 64
MAX_BLE_DEVICES_PER_MESSAGE = 64
MAX_CROP_BYTES = 256 * 1024
SAFE_CLASS = re.compile(r"^[a-z0-9 _-]{1,40}$")
SAFE_OBSERVER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")


@dataclass(frozen=True)
class ParsedDetection:
    """A resolver input and the sensor context resolution cannot consume."""

    detection: Detection
    context: dict[str, Any]


@dataclass(frozen=True)
class ParsedCameraFrame:
    observer: str
    observed_at: datetime
    context: dict[str, Any]
    detections: list[ParsedDetection]
    source_message_id: uuid.UUID | None


@dataclass(frozen=True)
class ParsedBLEScan:
    observer: str
    observed_at: datetime
    place: str | None
    scanner_device: str | None
    observations: list[BLEPresenceObservation]
    source_message_id: uuid.UUID | None
    outbox_pending: int | None
    outbox_oldest_age_seconds: float | None
    broker_connected: bool | None


def number(value: Any) -> float | None:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if math.isfinite(parsed) else None


def parse_camera_frame(payload: dict[str, Any]) -> ParsedCameraFrame | None:
    """Validate a complete camera report, including an empty scene."""

    observer = _text(payload.get("observer"), 64)
    observed_at = _timestamp(payload.get("captured_at"))
    if observer is None or not SAFE_OBSERVER.fullmatch(observer) or observed_at is None:
        return None

    place = _text(payload.get("place"), 120)
    device = _text(payload.get("device"), 120)
    detector = _text(payload.get("detector"), 120)
    latitude = number(payload.get("latitude"))
    longitude = number(payload.get("longitude"))
    frame_width = number(payload.get("frame_width"))
    frame_height = number(payload.get("frame_height"))
    brightness = number(payload.get("brightness"))
    spatial_frame_entity_id = _uuid(payload.get("spatial_frame_entity_id"))
    sensor_position = _position(payload.get("sensor_position_m"))
    if latitude is not None and not (-90.0 <= latitude <= 90.0):
        latitude = None
    if longitude is not None and not (-180.0 <= longitude <= 180.0):
        longitude = None

    detections: list[ParsedDetection] = []
    tracklets = payload.get("tracklets")
    if not isinstance(tracklets, list):
        return None
    for tracklet in tracklets[:MAX_TRACKLETS_PER_MESSAGE]:
        if not isinstance(tracklet, dict):
            continue
        object_class = str(tracklet.get("class", "")).strip().lower()
        if not SAFE_CLASS.fullmatch(object_class):
            continue
        local_id = _text(tracklet.get("local_id"), 128)
        if local_id is None:
            continue
        crop = tracklet.get("crop_jpeg_b64")
        if isinstance(crop, str) and len(crop) > MAX_CROP_BYTES:
            crop = None
        centre = tracklet.get("center") or [0.0, 0.0]
        try:
            x, y = float(centre[0]), float(centre[1])
            confidence = float(tracklet.get("confidence", 0.0))
            area = float(tracklet.get("area", 0.0))
        except (TypeError, ValueError, IndexError, KeyError):
            continue
        if not all(map(math.isfinite, (x, y, confidence, area))):
            continue
        local_position = _position(tracklet.get("position_m"))
        dimensions = _dimensions(tracklet.get("dimensions_m"))
        box = tracklet.get("bbox") or []
        nx = ny = nw = nh = None
        if frame_width and frame_height and isinstance(box, list) and len(box) == 4:
            values = [number(value) for value in box]
            coordinates = tuple(value for value in values if value is not None)
            if len(coordinates) == 4:
                x1, y1, x2, y2 = coordinates
                nx = ((x1 + x2) / 2) / frame_width
                ny = ((y1 + y2) / 2) / frame_height
                nw = abs(x2 - x1) / frame_width
                nh = abs(y2 - y1) / frame_height
        detections.append(
            ParsedDetection(
                detection=Detection(
                    observer=observer,
                    local_id=local_id,
                    object_class=object_class,
                    x=x,
                    y=y,
                    confidence=confidence,
                    observed_at=observed_at,
                    extent=math.sqrt(max(area, 1.0)),
                    crop_jpeg_b64=crop if isinstance(crop, str) else None,
                    place=place,
                ),
                context={
                    "place": place,
                    "device": device,
                    "detector": detector,
                    "latitude": latitude,
                    "longitude": longitude,
                    "frame_width": int(frame_width) if frame_width else None,
                    "frame_height": int(frame_height) if frame_height else None,
                    "brightness": brightness,
                    "nx": nx,
                    "ny": ny,
                    "nw": nw,
                    "nh": nh,
                    "track_age_frames": number(tracklet.get("track_age_frames")),
                    "edge_contact": bool(tracklet.get("edge_contact")),
                    "spatial_frame_entity_id": (
                        spatial_frame_entity_id if local_position is not None else None
                    ),
                    "local_x_m": local_position[0] if local_position else None,
                    "local_y_m": local_position[1] if local_position else None,
                    "local_z_m": local_position[2] if local_position else None,
                    "width_m": dimensions[0] if dimensions else None,
                    "depth_m": dimensions[1] if dimensions else None,
                    "height_m": dimensions[2] if dimensions else None,
                    "sensor_spatial_frame_entity_id": (
                        spatial_frame_entity_id if sensor_position is not None else None
                    ),
                    "sensor_local_x_m": sensor_position[0] if sensor_position else None,
                    "sensor_local_y_m": sensor_position[1] if sensor_position else None,
                    "sensor_local_z_m": sensor_position[2] if sensor_position else None,
                },
            )
        )
    identity = parse_message_identity(payload)
    context = {
        "place": place,
        "device": device,
        "detector": detector,
        "latitude": latitude,
        "longitude": longitude,
        "frame_width": int(frame_width) if frame_width else None,
        "frame_height": int(frame_height) if frame_height else None,
        "brightness": brightness,
        "sensor_spatial_frame_entity_id": (
            spatial_frame_entity_id if sensor_position is not None else None
        ),
        "sensor_local_x_m": sensor_position[0] if sensor_position else None,
        "sensor_local_y_m": sensor_position[1] if sensor_position else None,
        "sensor_local_z_m": sensor_position[2] if sensor_position else None,
        "sensor_outbox_pending": _nonnegative_integer(payload.get("sensor_outbox_pending")),
        "sensor_outbox_oldest_age_seconds": _nonnegative_number(
            payload.get("sensor_outbox_oldest_age_seconds")
        ),
        "sensor_broker_connected": _optional_boolean(payload.get("sensor_broker_connected")),
    }
    return ParsedCameraFrame(
        observer=observer,
        observed_at=observed_at,
        context=context,
        detections=detections,
        source_message_id=uuid.UUID(identity[1]) if identity else None,
    )


def parse_tracklet_detections(payload: dict[str, Any]) -> list[ParsedDetection]:
    frame = parse_camera_frame(payload)
    return [] if frame is None else frame.detections


def parse_ble_presence(
    payload: dict[str, Any], *, allowed_device_keys: Collection[str]
) -> list[BLEPresenceObservation]:
    """Accept only aliases the bridge operator explicitly allowed."""

    scan = parse_ble_scan(payload, allowed_device_keys=allowed_device_keys)
    return [] if scan is None else scan.observations


def verify_observation_payload(
    payload: dict[str, Any],
    *,
    signing_key: bytes,
    max_future_skew_seconds: float,
    max_past_age_seconds: float | None = None,
    now: datetime | None = None,
) -> bool:
    """Authenticate a message without rejecting legitimate durable backlog."""

    if (
        max_future_skew_seconds <= 0
        or (max_past_age_seconds is not None and max_past_age_seconds <= 0)
        or not verify_payload(payload, signing_key)
    ):
        return False
    captured_at = payload.get("captured_at")
    try:
        observed_at = datetime.fromisoformat(str(captured_at))
    except (TypeError, ValueError):
        return False
    if observed_at.tzinfo is None:
        return False
    reference = now or datetime.now(timezone.utc)
    if reference.tzinfo is None:
        reference = reference.replace(tzinfo=timezone.utc)
    age_seconds = (reference - observed_at).total_seconds()
    if age_seconds < -max_future_skew_seconds:
        return False
    return max_past_age_seconds is None or age_seconds <= max_past_age_seconds


def parse_message_identity(payload: dict[str, Any]) -> tuple[str, str] | None:
    observer = _text(payload.get("observer"), 64)
    if observer is None or not SAFE_OBSERVER.fullmatch(observer):
        return None
    try:
        message_id = str(uuid.UUID(str(payload.get("message_id"))))
    except (AttributeError, TypeError, ValueError):
        return None
    return observer, message_id


def parse_ble_scan(
    payload: dict[str, Any], *, allowed_device_keys: Collection[str]
) -> ParsedBLEScan | None:
    """Validate one completed scan, including scans with no decided presence."""

    observer = _text(payload.get("observer"), 64)
    observed_at = _timestamp(payload.get("captured_at"))
    if observer is None or not SAFE_OBSERVER.fullmatch(observer) or observed_at is None:
        return None
    presences = payload.get("presences")
    if not isinstance(presences, list):
        return None

    allowed = set(allowed_device_keys)
    identity = parse_message_identity(payload)
    source_message_id = uuid.UUID(identity[1]) if identity else None
    place = _text(payload.get("place"), 120)
    scanner_device = _text(payload.get("device"), 120)
    parsed: list[BLEPresenceObservation] = []
    seen: set[str] = set()
    for item in presences[:MAX_BLE_DEVICES_PER_MESSAGE]:
        if not isinstance(item, dict):
            continue
        device_key = _text(item.get("device_key"), 120)
        label = _text(item.get("label"), 120)
        present = item.get("present")
        if (
            device_key is None
            or not SAFE_DEVICE_KEY.fullmatch(device_key)
            or device_key not in allowed
            or device_key in seen
            or label is None
            or not isinstance(present, bool)
        ):
            continue
        rssi = number(item.get("rssi"))
        if present and (rssi is None or not -127.0 <= rssi <= 20.0):
            continue
        seen.add(device_key)
        parsed.append(
            BLEPresenceObservation(
                device_key=device_key,
                label=label,
                observer=observer,
                observed_at=observed_at,
                present=present,
                place=place,
                scanner_device=scanner_device,
                rssi=rssi if present else None,
                source_message_id=source_message_id,
            )
        )
    return ParsedBLEScan(
        observer=observer,
        observed_at=observed_at,
        place=place,
        scanner_device=scanner_device,
        observations=parsed,
        source_message_id=source_message_id,
        outbox_pending=_nonnegative_integer(payload.get("sensor_outbox_pending")),
        outbox_oldest_age_seconds=_nonnegative_number(
            payload.get("sensor_outbox_oldest_age_seconds")
        ),
        broker_connected=_optional_boolean(payload.get("sensor_broker_connected")),
    )


def _nonnegative_number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    parsed = number(value)
    return parsed if parsed is not None and parsed >= 0 else None


def _nonnegative_integer(value: Any) -> int | None:
    parsed = _nonnegative_number(value)
    return (
        int(parsed)
        if parsed is not None and parsed.is_integer() and parsed <= 2_147_483_647
        else None
    )


def _optional_boolean(value: Any) -> bool | None:
    return value if isinstance(value, bool) else None


def _text(value: Any, limit: int) -> str | None:
    text = str(value or "").strip()[:limit]
    return text or None


def _timestamp(value: Any) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    return parsed if parsed.tzinfo is not None else None


def _uuid(value: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError, AttributeError):
        return None


def _position(value: Any) -> tuple[float, float, float] | None:
    if not isinstance(value, list) or len(value) != 3:
        return None
    coordinates = tuple(number(item) for item in value)
    if any(item is None for item in coordinates):
        return None
    return coordinates  # type: ignore[return-value]


def _dimensions(value: Any) -> tuple[float, float, float] | None:
    dimensions = _position(value)
    if dimensions is None or any(value <= 0 for value in dimensions):
        return None
    return dimensions


__all__ = [
    "MAX_BLE_DEVICES_PER_MESSAGE",
    "MAX_CROP_BYTES",
    "MAX_TRACKLETS_PER_MESSAGE",
    "ParsedBLEScan",
    "ParsedCameraFrame",
    "ParsedDetection",
    "parse_message_identity",
    "parse_ble_scan",
    "parse_ble_presence",
    "parse_camera_frame",
    "parse_tracklet_detections",
    "verify_observation_payload",
]
