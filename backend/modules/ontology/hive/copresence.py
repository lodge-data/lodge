"""Cross-modal, room-level corroboration without cross-modal identity merges."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, replace
from datetime import datetime, timedelta

from sqlmodel import Session, col, select

from backend.core.ontology.registry.relationships import create_relationship
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.relationship_type_definitions import (
    CARDINALITY_MANY_TO_MANY,
    RelationshipTypeDefinition,
)
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.assets import AssetKind
from backend.modules.ontology.hive.ble_presence import BLE_DEVICE_TYPE, BLE_SOURCE
from backend.modules.ontology.hive.observations import HIVE_OBJECT_TYPE
from backend.modules.ontology.projection.contract import (
    complete_projection_run,
    start_projection_run,
)
from backend.modules.ontology.relationship_types.crud import create_relationship_type

CO_PRESENT = "co_present"


@dataclass(frozen=True)
class PersonPresence:
    entity_key: str
    observer: str
    place: str
    observed_at: datetime
    confidence: float


@dataclass(frozen=True)
class DevicePresence:
    device_key: str
    observer: str
    place: str
    observed_at: datetime
    present: bool
    rssi: float | None


@dataclass(frozen=True)
class CoPresenceWindow:
    device_key: str
    person_key: str
    place: str
    ble_observer: str
    camera_observer: str
    first_seen: datetime
    last_seen: datetime
    camera_confidence: float
    rssi: float | None


class CoPresenceTracker:
    """Build honest windows only while both modalities remain fresh."""

    def __init__(self, *, max_skew_seconds: float = 15.0) -> None:
        if max_skew_seconds <= 0:
            raise ValueError("max_skew_seconds must be positive")
        self.max_skew = timedelta(seconds=max_skew_seconds)
        self.people: dict[tuple[str, str], PersonPresence] = {}
        self.devices: dict[tuple[str, str], DevicePresence] = {}
        self.open: dict[tuple[str, str, str], CoPresenceWindow] = {}
        self.closed: list[CoPresenceWindow] = []

    def observe_person(self, presence: PersonPresence) -> None:
        key = (presence.place, presence.entity_key)
        prior = self.people.get(key)
        if prior is None or presence.observed_at >= prior.observed_at:
            self.people[key] = presence
            self._reconcile(presence.observed_at)

    def observe_device(self, presence: DevicePresence) -> None:
        key = (presence.place, presence.device_key)
        prior = self.devices.get(key)
        if prior is not None and presence.observed_at < prior.observed_at:
            return
        if presence.present:
            self.devices[key] = presence
        else:
            self.devices.pop(key, None)
        self._reconcile(presence.observed_at)

    def expire(self, now: datetime) -> None:
        self._reconcile(now)

    def drain_closed(self) -> list[CoPresenceWindow]:
        rows, self.closed = self.closed, []
        return rows

    def close_all(self) -> list[CoPresenceWindow]:
        self.closed.extend(self.open.values())
        self.open.clear()
        return self.drain_closed()

    def _reconcile(self, now: datetime) -> None:
        self.people = {
            key: value
            for key, value in self.people.items()
            if now - value.observed_at <= self.max_skew
        }
        self.devices = {
            key: value
            for key, value in self.devices.items()
            if now - value.observed_at <= self.max_skew
        }
        live: set[tuple[str, str, str]] = set()
        for (place, device_key), device in self.devices.items():
            for (person_place, person_key), person in self.people.items():
                if person_place != place:
                    continue
                if abs(device.observed_at - person.observed_at) > self.max_skew:
                    continue
                key = (device_key, person_key, place)
                live.add(key)
                corroborated_at = max(device.observed_at, person.observed_at)
                current = self.open.get(key)
                if current is None:
                    self.open[key] = CoPresenceWindow(
                        device_key=device_key,
                        person_key=person_key,
                        place=place,
                        ble_observer=device.observer,
                        camera_observer=person.observer,
                        first_seen=corroborated_at,
                        last_seen=corroborated_at,
                        camera_confidence=person.confidence,
                        rssi=device.rssi,
                    )
                elif corroborated_at >= current.last_seen:
                    self.open[key] = replace(
                        current,
                        last_seen=corroborated_at,
                        camera_confidence=person.confidence,
                        rssi=device.rssi,
                    )
        for key in [key for key in self.open if key not in live]:
            self.closed.append(self.open.pop(key))


def ensure_co_present_type(
    session: Session, *, project: Project, actor_id: uuid.UUID | None = None
) -> RelationshipTypeDefinition:
    existing = session.exec(
        select(RelationshipTypeDefinition)
        .where(col(RelationshipTypeDefinition.project_id) == project.id)
        .where(col(RelationshipTypeDefinition.name) == CO_PRESENT)
    ).first()
    if existing is not None:
        return existing
    return create_relationship_type(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=CO_PRESENT,
        display_name="Co-present",
        from_entity_type=BLE_DEVICE_TYPE,
        to_entity_type=HIVE_OBJECT_TYPE,
        cardinality=CARDINALITY_MANY_TO_MANY,
        description=(
            "An allow-listed Bluetooth device and a camera-observed person were "
            "reported in one place within a bounded time window. Corroboration of "
            "presence, never proof of the person's identity."
        ),
        created_by=actor_id,
    )


def record_copresence(
    session: Session,
    *,
    project_id: uuid.UUID,
    windows: list[CoPresenceWindow],
    actor_id: uuid.UUID | None = None,
) -> dict[str, int]:
    if not windows:
        return {"written": 0, "skipped": 0}
    project = session.get(Project, project_id)
    if project is None:
        raise ValueError(f"project {project_id} not found")
    ensure_co_present_type(session, project=project, actor_id=actor_id)
    source_datatable_id = _source_table_id(session, project_id=project_id, source=BLE_SOURCE)
    run, envelope = start_projection_run(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        source_asset_kind=AssetKind.DATATABLE,
        source_asset_id=source_datatable_id,
        trigger_kind="hive_cross_modal_presence",
        projector_id="hive.cross_modal_presence.v1",
        write_scope=f"hive:{project.id}:cross-modal-presence",
        actor_id=actor_id,
    )
    devices = _entities_by_identity(
        session, project_id=project_id, entity_type=BLE_DEVICE_TYPE, identity_column="device_key"
    )
    people = _entities_by_identity(
        session, project_id=project_id, entity_type=HIVE_OBJECT_TYPE, identity_column="entity_key"
    )
    written = skipped = 0
    for window in windows:
        device = devices.get(window.device_key)
        person = people.get(window.person_key)
        if device is None or person is None:
            skipped += 1
            continue
        create_relationship(
            session,
            project_id,
            device.id,
            person.id,
            CO_PRESENT,
            properties={
                "source": "hive:cross-modal-presence",
                "place": window.place,
                "ble_observer": window.ble_observer,
                "camera_observer": window.camera_observer,
                "rssi": window.rssi,
            },
            projection_envelope=replace(envelope, confidence=window.camera_confidence),
            valid_from=window.first_seen,
            valid_to=window.last_seen,
            distinct_valid_from=True,
        )
        written += 1
    complete_projection_run(
        session,
        run,
        metadata={"written": written, "skipped": skipped},
    )
    return {"written": written, "skipped": skipped}


def _entities_by_identity(
    session: Session, *, project_id: uuid.UUID, entity_type: str, identity_column: str
) -> dict[str, Entity]:
    entities = session.exec(
        select(Entity)
        .where(col(Entity.project_id) == project_id)
        .where(col(Entity.entity_type) == entity_type)
        .where(col(Entity.archived_at).is_(None))
    ).all()
    indexed: dict[str, Entity] = {}
    for entity in entities:
        identity = ((entity.properties or {}).get("_tabular") or {}).get("identity") or {}
        value = identity.get(identity_column)
        if value:
            indexed[str(value)] = entity
    return indexed


def _source_table_id(session: Session, *, project_id: uuid.UUID, source: str) -> uuid.UUID:
    table_id = session.exec(
        select(DataTable.id)
        .where(col(DataTable.project_id) == project_id)
        .where(col(DataTable.source_path) == source)
        .where(col(DataTable.archived_at).is_(None))
    ).first()
    if table_id is None:
        raise RuntimeError(f"Hive source table {source!r} does not exist")
    return table_id


__all__ = [
    "CO_PRESENT",
    "CoPresenceTracker",
    "CoPresenceWindow",
    "DevicePresence",
    "PersonPresence",
    "ensure_co_present_type",
    "record_copresence",
]
