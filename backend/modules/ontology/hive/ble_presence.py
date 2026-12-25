"""Allow-listed Bluetooth devices as operational ontology objects.

The scanner reports configured devices with RSSI when observed and reports
absence only after repeated completed misses. Silence is not absence. Raw
Bluetooth identifiers stay on the edge and never enter Lodge.
"""

from __future__ import annotations

import math
import re
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Iterable

import pandas as pd
from sqlmodel import Session

from backend.models.knowledge.entity_type_definitions import STRATUM_OPERATIONAL
from backend.modules.ontology.observations.positional import (
    PositionalBatchResult,
    PositionalFeed,
    ingest_positional_observations,
    utc,
)

BLE_DEVICE_TYPE = "hive_ble_device"
BLE_SOURCE = "hive:ble-presence"
SAFE_DEVICE_KEY = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _.@'-]{0,119}$")

BLE_FEED = PositionalFeed(
    entity_type=BLE_DEVICE_TYPE,
    entity_display_name="Bluetooth device",
    entity_description=(
        "An allow-listed Bluetooth device observed by one or more edge scanners. "
        "Presence, signal strength, scanner and place are retained as time-series "
        "evidence; a missed device in a completed scan is an explicit absence."
    ),
    table_display_name="Hive Bluetooth presence",
    source=BLE_SOURCE,
    physical_name_hint="hive_ble_presence",
    fix_key=("observer", "device_key", "observed_at"),
    identity_column="device_key",
    name_column="label",
    time_series=(
        {
            "property": "present",
            "timestamp_column": "observed_at",
            "value_column": "present",
            "value_type": "boolean",
        },
        {
            "property": "rssi",
            "timestamp_column": "observed_at",
            "value_column": "rssi",
            "value_type": "number",
        },
        {
            "property": "place",
            "timestamp_column": "observed_at",
            "value_column": "place",
            "value_type": "string",
        },
        {
            "property": "observer",
            "timestamp_column": "observed_at",
            "value_column": "observer",
            "value_type": "string",
        },
    ),
    properties=(
        {"name": "device_key", "type": "string"},
        {"name": "label", "type": "string"},
        {"name": "present", "type": "boolean"},
        {"name": "rssi", "type": "number"},
        {"name": "place", "type": "string"},
        {"name": "observer", "type": "string"},
        {"name": "scanner_device", "type": "string"},
        {"name": "modality", "type": "string"},
    ),
    property_mappings=(
        {"column": "scanner_device", "property": "scanner_device"},
        {"column": "modality", "property": "modality"},
    ),
    mapping_title="Hive Bluetooth presence mapping",
    icon="radio",
    color="#a855f7",
    stratum=STRATUM_OPERATIONAL,
    operational_config={
        "enabled": True,
        "initial_state": "unknown",
        "states": [
            {"name": "unknown", "display_name": "Unknown", "color": "#64748b"},
            {"name": "present", "display_name": "Present", "color": "#16a34a"},
            {"name": "absent", "display_name": "Absent", "color": "#dc2626"},
        ],
    },
    projection_trigger_kind="hive_ble_feed",
    evidence_columns=({"name": "source_message_id", "type": "string"},),
    observation_bindings={
        "state": {
            "value_column": "present",
            "observed_at_column": "observed_at",
            "value_to_state": {"true": "present", "false": "absent"},
            "context_columns": ["observer", "place", "rssi"],
        }
    },
)


@dataclass(frozen=True)
class BLEPresenceObservation:
    """One allow-listed device's result from one completed BLE scan."""

    device_key: str
    label: str
    observer: str
    observed_at: datetime
    present: bool
    place: str | None = None
    scanner_device: str | None = None
    rssi: float | None = None
    source_message_id: uuid.UUID | None = None


def ingest_ble_presence(
    session: Session,
    *,
    project_id: uuid.UUID,
    observations: Iterable[BLEPresenceObservation],
    actor_id: uuid.UUID | None = None,
) -> PositionalBatchResult:
    """Persist a completed scan and reconcile each device's operating state."""

    batch = _validated(observations)
    if not batch:
        raise ValueError("a Bluetooth presence batch must contain at least one observation")
    return ingest_positional_observations(
        session,
        project_id=project_id,
        feed=BLE_FEED,
        frame=_frame(batch),
        actor_id=actor_id,
    )


def _validated(observations: Iterable[BLEPresenceObservation]) -> list[BLEPresenceObservation]:
    latest: dict[tuple[str, str, datetime], BLEPresenceObservation] = {}
    for row in observations:
        device_key = row.device_key.strip()
        label = row.label.strip()
        observer = row.observer.strip()
        if not device_key or not label or not observer:
            raise ValueError("every Bluetooth observation needs device_key, label and observer")
        if not SAFE_DEVICE_KEY.fullmatch(device_key):
            raise ValueError("Bluetooth device_key contains unsupported characters")
        if len(label) > 120 or len(observer) > 64:
            raise ValueError("Bluetooth label or observer exceeds its storage boundary")
        if not isinstance(row.present, bool):
            raise ValueError("Bluetooth present must be a boolean")
        if row.place and len(row.place.strip()) > 120:
            raise ValueError("Bluetooth place exceeds its storage boundary")
        if row.scanner_device and len(row.scanner_device.strip()) > 120:
            raise ValueError("Bluetooth scanner_device exceeds its storage boundary")
        rssi = None if row.rssi is None else float(row.rssi)
        if row.present and rssi is None:
            raise ValueError("a present Bluetooth observation needs RSSI evidence")
        if rssi is not None and (not math.isfinite(rssi) or not -127.0 <= rssi <= 20.0):
            raise ValueError("Bluetooth RSSI must be finite and between -127 and 20 dBm")
        if not row.present:
            rssi = None
        normalized = BLEPresenceObservation(
            device_key=device_key,
            label=label,
            observer=observer,
            observed_at=utc(row.observed_at),
            present=bool(row.present),
            place=(row.place or "").strip() or None,
            scanner_device=(row.scanner_device or "").strip() or None,
            rssi=rssi,
            source_message_id=row.source_message_id,
        )
        latest[(observer, device_key, normalized.observed_at)] = normalized
    return list(latest.values())


def _frame(rows: list[BLEPresenceObservation]) -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "observer": row.observer,
                "device_key": row.device_key,
                "label": row.label,
                "observed_at": row.observed_at.isoformat(),
                "present": row.present,
                "rssi": row.rssi,
                "place": row.place or "",
                "scanner_device": row.scanner_device or "",
                "modality": "ble",
                "source_message_id": str(row.source_message_id or ""),
            }
            for row in rows
        ]
    )


__all__ = [
    "BLE_DEVICE_TYPE",
    "BLE_FEED",
    "BLE_SOURCE",
    "SAFE_DEVICE_KEY",
    "BLEPresenceObservation",
    "ingest_ble_presence",
]
