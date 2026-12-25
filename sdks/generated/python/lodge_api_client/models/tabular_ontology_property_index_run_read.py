from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.run_health import RunHealth
    from ..models.tabular_ontology_property_index_run_read_telemetry import TabularOntologyPropertyIndexRunReadTelemetry


T = TypeVar("T", bound="TabularOntologyPropertyIndexRunRead")


@_attrs_define
class TabularOntologyPropertyIndexRunRead:
    """
    Attributes:
        active_stage_heartbeat_at (datetime.datetime | None):
        active_stage_started_at (datetime.datetime | None):
        cancel_requested_at (datetime.datetime | None):
        completed_at (datetime.datetime | None):
        created_at (datetime.datetime):
        cursor_entity_id (None | UUID):
        error (None | str):
        health (RunHealth): The lifecycle half of a run, for embedding in a Read model.
        id (UUID):
        materialization_run_id (UUID):
        rows_processed (int):
        rows_total (int):
        stage (str):
        status (str):
        telemetry (TabularOntologyPropertyIndexRunReadTelemetry):
        updated_at (datetime.datetime):
        replaces_run_id (None | Unset | UUID):
    """

    active_stage_heartbeat_at: datetime.datetime | None
    active_stage_started_at: datetime.datetime | None
    cancel_requested_at: datetime.datetime | None
    completed_at: datetime.datetime | None
    created_at: datetime.datetime
    cursor_entity_id: None | UUID
    error: None | str
    health: RunHealth
    id: UUID
    materialization_run_id: UUID
    rows_processed: int
    rows_total: int
    stage: str
    status: str
    telemetry: TabularOntologyPropertyIndexRunReadTelemetry
    updated_at: datetime.datetime
    replaces_run_id: None | Unset | UUID = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        active_stage_heartbeat_at: None | str
        if isinstance(self.active_stage_heartbeat_at, datetime.datetime):
            active_stage_heartbeat_at = self.active_stage_heartbeat_at.isoformat()
        else:
            active_stage_heartbeat_at = self.active_stage_heartbeat_at

        active_stage_started_at: None | str
        if isinstance(self.active_stage_started_at, datetime.datetime):
            active_stage_started_at = self.active_stage_started_at.isoformat()
        else:
            active_stage_started_at = self.active_stage_started_at

        cancel_requested_at: None | str
        if isinstance(self.cancel_requested_at, datetime.datetime):
            cancel_requested_at = self.cancel_requested_at.isoformat()
        else:
            cancel_requested_at = self.cancel_requested_at

        completed_at: None | str
        if isinstance(self.completed_at, datetime.datetime):
            completed_at = self.completed_at.isoformat()
        else:
            completed_at = self.completed_at

        created_at = self.created_at.isoformat()

        cursor_entity_id: None | str
        if isinstance(self.cursor_entity_id, UUID):
            cursor_entity_id = str(self.cursor_entity_id)
        else:
            cursor_entity_id = self.cursor_entity_id

        error: None | str
        error = self.error

        health = self.health.to_dict()

        id = str(self.id)

        materialization_run_id = str(self.materialization_run_id)

        rows_processed = self.rows_processed

        rows_total = self.rows_total

        stage = self.stage

        status = self.status

        telemetry = self.telemetry.to_dict()

        updated_at = self.updated_at.isoformat()

        replaces_run_id: None | str | Unset
        if isinstance(self.replaces_run_id, Unset):
            replaces_run_id = UNSET
        elif isinstance(self.replaces_run_id, UUID):
            replaces_run_id = str(self.replaces_run_id)
        else:
            replaces_run_id = self.replaces_run_id

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "active_stage_heartbeat_at": active_stage_heartbeat_at,
                "active_stage_started_at": active_stage_started_at,
                "cancel_requested_at": cancel_requested_at,
                "completed_at": completed_at,
                "created_at": created_at,
                "cursor_entity_id": cursor_entity_id,
                "error": error,
                "health": health,
                "id": id,
                "materialization_run_id": materialization_run_id,
                "rows_processed": rows_processed,
                "rows_total": rows_total,
                "stage": stage,
                "status": status,
                "telemetry": telemetry,
                "updated_at": updated_at,
            }
        )
        if replaces_run_id is not UNSET:
            field_dict["replaces_run_id"] = replaces_run_id

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.run_health import RunHealth  # noqa: PLC0415
        from ..models.tabular_ontology_property_index_run_read_telemetry import (
            TabularOntologyPropertyIndexRunReadTelemetry,  # noqa: PLC0415
        )

        d = dict(src_dict)

        def _parse_active_stage_heartbeat_at(data: object) -> datetime.datetime | None:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                active_stage_heartbeat_at_type_0 = datetime.datetime.fromisoformat(data)

                return active_stage_heartbeat_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None, data)

        active_stage_heartbeat_at = _parse_active_stage_heartbeat_at(d.pop("active_stage_heartbeat_at"))

        def _parse_active_stage_started_at(data: object) -> datetime.datetime | None:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                active_stage_started_at_type_0 = datetime.datetime.fromisoformat(data)

                return active_stage_started_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None, data)

        active_stage_started_at = _parse_active_stage_started_at(d.pop("active_stage_started_at"))

        def _parse_cancel_requested_at(data: object) -> datetime.datetime | None:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                cancel_requested_at_type_0 = datetime.datetime.fromisoformat(data)

                return cancel_requested_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None, data)

        cancel_requested_at = _parse_cancel_requested_at(d.pop("cancel_requested_at"))

        def _parse_completed_at(data: object) -> datetime.datetime | None:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                completed_at_type_0 = datetime.datetime.fromisoformat(data)

                return completed_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None, data)

        completed_at = _parse_completed_at(d.pop("completed_at"))

        created_at = datetime.datetime.fromisoformat(d.pop("created_at"))

        def _parse_cursor_entity_id(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                cursor_entity_id_type_0 = UUID(data)

                return cursor_entity_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        cursor_entity_id = _parse_cursor_entity_id(d.pop("cursor_entity_id"))

        def _parse_error(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        error = _parse_error(d.pop("error"))

        health = RunHealth.from_dict(d.pop("health"))

        id = UUID(d.pop("id"))

        materialization_run_id = UUID(d.pop("materialization_run_id"))

        rows_processed = d.pop("rows_processed")

        rows_total = d.pop("rows_total")

        stage = d.pop("stage")

        status = d.pop("status")

        telemetry = TabularOntologyPropertyIndexRunReadTelemetry.from_dict(d.pop("telemetry"))

        updated_at = datetime.datetime.fromisoformat(d.pop("updated_at"))

        def _parse_replaces_run_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                replaces_run_id_type_0 = UUID(data)

                return replaces_run_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        replaces_run_id = _parse_replaces_run_id(d.pop("replaces_run_id", UNSET))

        tabular_ontology_property_index_run_read = cls(
            active_stage_heartbeat_at=active_stage_heartbeat_at,
            active_stage_started_at=active_stage_started_at,
            cancel_requested_at=cancel_requested_at,
            completed_at=completed_at,
            created_at=created_at,
            cursor_entity_id=cursor_entity_id,
            error=error,
            health=health,
            id=id,
            materialization_run_id=materialization_run_id,
            rows_processed=rows_processed,
            rows_total=rows_total,
            stage=stage,
            status=status,
            telemetry=telemetry,
            updated_at=updated_at,
            replaces_run_id=replaces_run_id,
        )

        tabular_ontology_property_index_run_read.additional_properties = d
        return tabular_ontology_property_index_run_read

    @property
    def additional_keys(self) -> list[str]:
        return list(self.additional_properties.keys())

    def __getitem__(self, key: str) -> Any:
        return self.additional_properties[key]

    def __setitem__(self, key: str, value: Any) -> None:
        self.additional_properties[key] = value

    def __delitem__(self, key: str) -> None:
        del self.additional_properties[key]

    def __contains__(self, key: str) -> bool:
        return key in self.additional_properties
