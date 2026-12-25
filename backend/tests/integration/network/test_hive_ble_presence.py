from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest
from sqlmodel import Session, col, select

from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.ontology_operations import (
    OntologyObjectState,
    OntologyObjectStateTransition,
)
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.hive.ble_presence import (
    BLE_DEVICE_TYPE,
    BLEPresenceObservation,
    ingest_ble_presence,
)
from backend.modules.ontology.hive.copresence import (
    CO_PRESENT,
    CoPresenceWindow,
    record_copresence,
)
from backend.modules.ontology.hive.observations import HiveObservation, ingest_hive_observations
from backend.modules.ontology.tabular_mapping.common import MappingValidationError
from backend.modules.ontology.tabular_mapping.service import create_manual_tabular_mapping

pytestmark = [
    pytest.mark.integration,
    pytest.mark.usefixtures("acting_admin", "native_scratch_for_small_tests"),
]
T0 = datetime(2026, 8, 20, 12, 0, tzinfo=timezone.utc)


def ble(*, at: int, present: bool) -> BLEPresenceObservation:
    return BLEPresenceObservation(
        device_key="mark-phone",
        label="Mark's phone",
        observer="bedroom-ble",
        observed_at=T0 + timedelta(seconds=at),
        present=present,
        place="bedroom",
        scanner_device="Mac Bluetooth",
        rssi=-55 if present else None,
    )


def ble_entity(session: Session, project: Project) -> Entity:
    return session.exec(
        select(Entity)
        .where(col(Entity.project_id) == project.id)
        .where(col(Entity.entity_type) == BLE_DEVICE_TYPE)
    ).one()


def test_ble_presence_materializes_and_drives_operational_state(
    db_session: Session, project: Project
) -> None:
    first = ingest_ble_presence(
        db_session,
        project_id=project.id,
        observations=[ble(at=0, present=True)],
        actor_id=project.owner_id,
    )
    assert first.rematerialized is True
    entity = ble_entity(db_session, project)
    assert entity.canonical_name == "Mark's phone"

    state = db_session.exec(
        select(OntologyObjectState).where(col(OntologyObjectState.entity_id) == entity.id)
    ).one()
    assert state.state == "present"
    assert state.state_context["place"] == "bedroom"
    transitions = db_session.exec(
        select(OntologyObjectStateTransition)
        .where(col(OntologyObjectStateTransition.entity_id) == entity.id)
        .order_by(col(OntologyObjectStateTransition.entered_at))
    ).all()
    assert [row.to_state for row in transitions] == ["unknown", "present"]

    second = ingest_ble_presence(
        db_session,
        project_id=project.id,
        observations=[ble(at=10, present=False)],
        actor_id=project.owner_id,
    )
    assert second.rematerialized is False
    db_session.refresh(state)
    assert state.state == "absent"


def test_old_scan_cannot_regress_newer_operational_state(
    db_session: Session, project: Project
) -> None:
    ingest_ble_presence(
        db_session,
        project_id=project.id,
        observations=[ble(at=10, present=True)],
        actor_id=project.owner_id,
    )
    ingest_ble_presence(
        db_session,
        project_id=project.id,
        observations=[ble(at=0, present=False)],
        actor_id=project.owner_id,
    )
    entity = ble_entity(db_session, project)
    state = db_session.exec(
        select(OntologyObjectState).where(col(OntologyObjectState.entity_id) == entity.id)
    ).one()
    assert state.state == "present"
    assert state.state_context["observed_at"] == (T0 + timedelta(seconds=10)).isoformat()


def test_approved_mapping_version_controls_state_without_adapter_changes(
    db_session: Session, project: Project
) -> None:
    first = ingest_ble_presence(
        db_session,
        project_id=project.id,
        observations=[ble(at=0, present=True)],
        actor_id=project.owner_id,
    )
    table = db_session.get(DataTable, first.datatable_id)
    original = db_session.get(TabularOntologyMapping, first.mapping_id)
    assert table is not None and original is not None

    config = deepcopy(original.mapping_config)
    config["observation_bindings"]["state"]["value_to_state"] = {
        "true": "absent",
        "false": "present",
    }
    replacement = create_manual_tabular_mapping(
        db_session,
        datatable=table,
        project_id=project.id,
        tenant_id=project.tenant_id,
        actor_id=None,
        mapping_config=config,
        title="Operator BLE lifecycle mapping",
        proposed_by="operator",
    )

    second = ingest_ble_presence(
        db_session,
        project_id=project.id,
        observations=[ble(at=10, present=True)],
        actor_id=project.owner_id,
    )
    entity = ble_entity(db_session, project)
    state = db_session.exec(
        select(OntologyObjectState).where(col(OntologyObjectState.entity_id) == entity.id)
    ).one()
    assert second.mapping_id == replacement.id
    assert second.rematerialized is True
    assert second.state_observation_count == 1
    assert state.state == "absent"
    assert state.state_context["mapping_id"] == str(replacement.id)


@pytest.mark.parametrize(
    ("mutate", "error"),
    [
        (
            lambda config: config["observation_bindings"]["state"]["value_to_state"].update(
                {"true": "teleported"}
            ),
            "undeclared states",
        ),
        (
            lambda config: config["observation_bindings"].update(
                {
                    "spatial": {
                        "frame_entity_id_column": "device_key",
                        "x_m_column": "rssi",
                        "y_m_column": "rssi",
                        "z_m_column": "rssi",
                        "observed_at_column": "observed_at",
                        "qx_column": "rssi",
                    }
                }
            ),
            "quaternion columns must be supplied together",
        ),
    ],
)
def test_invalid_observation_bindings_cannot_be_approved(
    db_session: Session,
    project: Project,
    mutate,
    error: str,
) -> None:
    first = ingest_ble_presence(
        db_session,
        project_id=project.id,
        observations=[ble(at=0, present=True)],
        actor_id=project.owner_id,
    )
    table = db_session.get(DataTable, first.datatable_id)
    original = db_session.get(TabularOntologyMapping, first.mapping_id)
    assert table is not None and original is not None
    config = deepcopy(original.mapping_config)
    mutate(config)

    with pytest.raises(MappingValidationError, match=error):
        create_manual_tabular_mapping(
            db_session,
            datatable=table,
            project_id=project.id,
            tenant_id=project.tenant_id,
            actor_id=None,
            mapping_config=config,
            title="Invalid observation mapping",
            proposed_by="operator",
        )


@pytest.mark.parametrize("rssi", [float("nan"), float("inf"), -128.0, 21.0])
def test_direct_ingest_rejects_invalid_rssi(
    db_session: Session, project: Project, rssi: float
) -> None:
    with pytest.raises(ValueError, match="RSSI must be finite"):
        ingest_ble_presence(
            db_session,
            project_id=project.id,
            observations=[replace(ble(at=0, present=True), rssi=rssi)],
            actor_id=project.owner_id,
        )


def test_cross_modal_presence_is_a_relationship_not_an_identity_merge(
    db_session: Session, project: Project
) -> None:
    ingest_hive_observations(
        db_session,
        project_id=project.id,
        observations=[
            HiveObservation(
                entity_key="person-1",
                observer="bedroom-camera",
                observed_at=T0,
                object_class="person",
                x=100,
                y=100,
                confidence=0.82,
                local_id="bedroom-camera/t/1",
                resolution_reason="fixture identity assignment",
                resolution_is_new=True,
                extent_px=100,
                label="person",
                place="bedroom",
            )
        ],
        actor_id=project.owner_id,
    )
    ingest_ble_presence(
        db_session,
        project_id=project.id,
        observations=[ble(at=3, present=True)],
        actor_id=project.owner_id,
    )
    result = record_copresence(
        db_session,
        project_id=project.id,
        windows=[
            CoPresenceWindow(
                device_key="mark-phone",
                person_key="person-1",
                place="bedroom",
                ble_observer="bedroom-ble",
                camera_observer="bedroom-camera",
                first_seen=T0 + timedelta(seconds=3),
                last_seen=T0 + timedelta(seconds=8),
                camera_confidence=0.82,
                rssi=-55,
            )
        ],
        actor_id=project.owner_id,
    )
    assert result == {"written": 1, "skipped": 0}
    entities = db_session.exec(select(Entity).where(col(Entity.project_id) == project.id)).all()
    assert {(row.entity_type, row.canonical_name) for row in entities} == {
        ("hive_object", "person"),
        (BLE_DEVICE_TYPE, "Mark's phone"),
    }
    relationship = db_session.exec(
        select(EntityRelationship).where(col(EntityRelationship.relationship_type) == CO_PRESENT)
    ).one()
    assert relationship.valid_from == T0 + timedelta(seconds=3)
    assert relationship.valid_to == T0 + timedelta(seconds=8)
    assert relationship.properties["place"] == "bedroom"

    replay = CoPresenceWindow(
        device_key="mark-phone",
        person_key="person-1",
        place="bedroom",
        ble_observer="bedroom-ble",
        camera_observer="bedroom-camera",
        first_seen=T0 + timedelta(seconds=3),
        last_seen=T0 + timedelta(seconds=12),
        camera_confidence=0.82,
        rssi=-55,
    )
    assert record_copresence(
        db_session, project_id=project.id, windows=[replay], actor_id=project.owner_id
    ) == {
        "written": 1,
        "skipped": 0,
    }
    db_session.refresh(relationship)
    assert relationship.valid_to == replay.last_seen
    assert (
        len(
            db_session.exec(
                select(EntityRelationship).where(
                    col(EntityRelationship.relationship_type) == CO_PRESENT
                )
            ).all()
        )
        == 1
    )
