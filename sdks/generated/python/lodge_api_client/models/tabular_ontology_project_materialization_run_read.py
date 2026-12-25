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
    from ..models.tabular_ontology_project_materialization_run_read_execution_options import (
        TabularOntologyProjectMaterializationRunReadExecutionOptions,
    )
    from ..models.tabular_ontology_project_materialization_run_read_failures_item import (
        TabularOntologyProjectMaterializationRunReadFailuresItem,
    )
    from ..models.tabular_ontology_project_materialization_run_read_phase_progress import (
        TabularOntologyProjectMaterializationRunReadPhaseProgress,
    )
    from ..models.tabular_ontology_property_index_run_read import TabularOntologyPropertyIndexRunRead


T = TypeVar("T", bound="TabularOntologyProjectMaterializationRunRead")


@_attrs_define
class TabularOntologyProjectMaterializationRunRead:
    """Materialization run with the operator-facing source labels.

    Attributes:
        actor_id (None | UUID):
        cancel_requested_at (datetime.datetime | None):
        completed_at (datetime.datetime | None):
        created_at (datetime.datetime):
        datatable_id (UUID):
        datatable_name (str):
        entity_count (int | None):
        error (None | str):
        execution_options (TabularOntologyProjectMaterializationRunReadExecutionOptions):
        failed_row_count (int | None):
        failures (list[TabularOntologyProjectMaterializationRunReadFailuresItem]):
        health (RunHealth): The lifecycle half of a run, for embedding in a Read model.
        id (UUID):
        lease_expires_at (datetime.datetime | None):
        mapping_id (UUID):
        mapping_name (str):
        project_id (UUID):
        relationship_count (int | None):
        row_count (int | None):
        rows_processed (int):
        rows_total (int):
        schema_fingerprint (str):
        source_transaction_id (None | UUID):
        stage (None | str):
        started_at (datetime.datetime):
        status (str):
        updated_at (datetime.datetime):
        active_stage_heartbeat_at (datetime.datetime | None | Unset):
        active_stage_started_at (datetime.datetime | None | Unset):
        counts_unavailable_reason (None | str | Unset):
        estimated_wait_seconds (int | None | Unset):
        first_claimed_at (datetime.datetime | None | Unset):
        phase_progress (TabularOntologyProjectMaterializationRunReadPhaseProgress | Unset):
        property_index (None | TabularOntologyPropertyIndexRunRead | Unset):
        queue_position (int | None | Unset):
        unchanged_input_of_run_id (None | Unset | UUID):
        unresolved_target_count (int | Unset):  Default: 0.
    """

    actor_id: None | UUID
    cancel_requested_at: datetime.datetime | None
    completed_at: datetime.datetime | None
    created_at: datetime.datetime
    datatable_id: UUID
    datatable_name: str
    entity_count: int | None
    error: None | str
    execution_options: TabularOntologyProjectMaterializationRunReadExecutionOptions
    failed_row_count: int | None
    failures: list[TabularOntologyProjectMaterializationRunReadFailuresItem]
    health: RunHealth
    id: UUID
    lease_expires_at: datetime.datetime | None
    mapping_id: UUID
    mapping_name: str
    project_id: UUID
    relationship_count: int | None
    row_count: int | None
    rows_processed: int
    rows_total: int
    schema_fingerprint: str
    source_transaction_id: None | UUID
    stage: None | str
    started_at: datetime.datetime
    status: str
    updated_at: datetime.datetime
    active_stage_heartbeat_at: datetime.datetime | None | Unset = UNSET
    active_stage_started_at: datetime.datetime | None | Unset = UNSET
    counts_unavailable_reason: None | str | Unset = UNSET
    estimated_wait_seconds: int | None | Unset = UNSET
    first_claimed_at: datetime.datetime | None | Unset = UNSET
    phase_progress: TabularOntologyProjectMaterializationRunReadPhaseProgress | Unset = UNSET
    property_index: None | TabularOntologyPropertyIndexRunRead | Unset = UNSET
    queue_position: int | None | Unset = UNSET
    unchanged_input_of_run_id: None | Unset | UUID = UNSET
    unresolved_target_count: int | Unset = 0
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.tabular_ontology_property_index_run_read import TabularOntologyPropertyIndexRunRead  # noqa: PLC0415

        actor_id: None | str
        if isinstance(self.actor_id, UUID):
            actor_id = str(self.actor_id)
        else:
            actor_id = self.actor_id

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

        datatable_id = str(self.datatable_id)

        datatable_name = self.datatable_name

        entity_count: int | None
        entity_count = self.entity_count

        error: None | str
        error = self.error

        execution_options = self.execution_options.to_dict()

        failed_row_count: int | None
        failed_row_count = self.failed_row_count

        failures = []
        for failures_item_data in self.failures:
            failures_item = failures_item_data.to_dict()
            failures.append(failures_item)

        health = self.health.to_dict()

        id = str(self.id)

        lease_expires_at: None | str
        if isinstance(self.lease_expires_at, datetime.datetime):
            lease_expires_at = self.lease_expires_at.isoformat()
        else:
            lease_expires_at = self.lease_expires_at

        mapping_id = str(self.mapping_id)

        mapping_name = self.mapping_name

        project_id = str(self.project_id)

        relationship_count: int | None
        relationship_count = self.relationship_count

        row_count: int | None
        row_count = self.row_count

        rows_processed = self.rows_processed

        rows_total = self.rows_total

        schema_fingerprint = self.schema_fingerprint

        source_transaction_id: None | str
        if isinstance(self.source_transaction_id, UUID):
            source_transaction_id = str(self.source_transaction_id)
        else:
            source_transaction_id = self.source_transaction_id

        stage: None | str
        stage = self.stage

        started_at = self.started_at.isoformat()

        status = self.status

        updated_at = self.updated_at.isoformat()

        active_stage_heartbeat_at: None | str | Unset
        if isinstance(self.active_stage_heartbeat_at, Unset):
            active_stage_heartbeat_at = UNSET
        elif isinstance(self.active_stage_heartbeat_at, datetime.datetime):
            active_stage_heartbeat_at = self.active_stage_heartbeat_at.isoformat()
        else:
            active_stage_heartbeat_at = self.active_stage_heartbeat_at

        active_stage_started_at: None | str | Unset
        if isinstance(self.active_stage_started_at, Unset):
            active_stage_started_at = UNSET
        elif isinstance(self.active_stage_started_at, datetime.datetime):
            active_stage_started_at = self.active_stage_started_at.isoformat()
        else:
            active_stage_started_at = self.active_stage_started_at

        counts_unavailable_reason: None | str | Unset
        if isinstance(self.counts_unavailable_reason, Unset):
            counts_unavailable_reason = UNSET
        else:
            counts_unavailable_reason = self.counts_unavailable_reason

        estimated_wait_seconds: int | None | Unset
        if isinstance(self.estimated_wait_seconds, Unset):
            estimated_wait_seconds = UNSET
        else:
            estimated_wait_seconds = self.estimated_wait_seconds

        first_claimed_at: None | str | Unset
        if isinstance(self.first_claimed_at, Unset):
            first_claimed_at = UNSET
        elif isinstance(self.first_claimed_at, datetime.datetime):
            first_claimed_at = self.first_claimed_at.isoformat()
        else:
            first_claimed_at = self.first_claimed_at

        phase_progress: dict[str, Any] | Unset = UNSET
        if not isinstance(self.phase_progress, Unset):
            phase_progress = self.phase_progress.to_dict()

        property_index: dict[str, Any] | None | Unset
        if isinstance(self.property_index, Unset):
            property_index = UNSET
        elif isinstance(self.property_index, TabularOntologyPropertyIndexRunRead):
            property_index = self.property_index.to_dict()
        else:
            property_index = self.property_index

        queue_position: int | None | Unset
        if isinstance(self.queue_position, Unset):
            queue_position = UNSET
        else:
            queue_position = self.queue_position

        unchanged_input_of_run_id: None | str | Unset
        if isinstance(self.unchanged_input_of_run_id, Unset):
            unchanged_input_of_run_id = UNSET
        elif isinstance(self.unchanged_input_of_run_id, UUID):
            unchanged_input_of_run_id = str(self.unchanged_input_of_run_id)
        else:
            unchanged_input_of_run_id = self.unchanged_input_of_run_id

        unresolved_target_count = self.unresolved_target_count

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "actor_id": actor_id,
                "cancel_requested_at": cancel_requested_at,
                "completed_at": completed_at,
                "created_at": created_at,
                "datatable_id": datatable_id,
                "datatable_name": datatable_name,
                "entity_count": entity_count,
                "error": error,
                "execution_options": execution_options,
                "failed_row_count": failed_row_count,
                "failures": failures,
                "health": health,
                "id": id,
                "lease_expires_at": lease_expires_at,
                "mapping_id": mapping_id,
                "mapping_name": mapping_name,
                "project_id": project_id,
                "relationship_count": relationship_count,
                "row_count": row_count,
                "rows_processed": rows_processed,
                "rows_total": rows_total,
                "schema_fingerprint": schema_fingerprint,
                "source_transaction_id": source_transaction_id,
                "stage": stage,
                "started_at": started_at,
                "status": status,
                "updated_at": updated_at,
            }
        )
        if active_stage_heartbeat_at is not UNSET:
            field_dict["active_stage_heartbeat_at"] = active_stage_heartbeat_at
        if active_stage_started_at is not UNSET:
            field_dict["active_stage_started_at"] = active_stage_started_at
        if counts_unavailable_reason is not UNSET:
            field_dict["counts_unavailable_reason"] = counts_unavailable_reason
        if estimated_wait_seconds is not UNSET:
            field_dict["estimated_wait_seconds"] = estimated_wait_seconds
        if first_claimed_at is not UNSET:
            field_dict["first_claimed_at"] = first_claimed_at
        if phase_progress is not UNSET:
            field_dict["phase_progress"] = phase_progress
        if property_index is not UNSET:
            field_dict["property_index"] = property_index
        if queue_position is not UNSET:
            field_dict["queue_position"] = queue_position
        if unchanged_input_of_run_id is not UNSET:
            field_dict["unchanged_input_of_run_id"] = unchanged_input_of_run_id
        if unresolved_target_count is not UNSET:
            field_dict["unresolved_target_count"] = unresolved_target_count

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.run_health import RunHealth  # noqa: PLC0415
        from ..models.tabular_ontology_project_materialization_run_read_execution_options import (
            TabularOntologyProjectMaterializationRunReadExecutionOptions,  # noqa: PLC0415
        )
        from ..models.tabular_ontology_project_materialization_run_read_failures_item import (
            TabularOntologyProjectMaterializationRunReadFailuresItem,  # noqa: PLC0415
        )
        from ..models.tabular_ontology_project_materialization_run_read_phase_progress import (
            TabularOntologyProjectMaterializationRunReadPhaseProgress,  # noqa: PLC0415
        )
        from ..models.tabular_ontology_property_index_run_read import TabularOntologyPropertyIndexRunRead  # noqa: PLC0415

        d = dict(src_dict)

        def _parse_actor_id(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                actor_id_type_0 = UUID(data)

                return actor_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        actor_id = _parse_actor_id(d.pop("actor_id"))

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

        datatable_id = UUID(d.pop("datatable_id"))

        datatable_name = d.pop("datatable_name")

        def _parse_entity_count(data: object) -> int | None:
            if data is None:
                return data
            return cast(int | None, data)

        entity_count = _parse_entity_count(d.pop("entity_count"))

        def _parse_error(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        error = _parse_error(d.pop("error"))

        execution_options = TabularOntologyProjectMaterializationRunReadExecutionOptions.from_dict(
            d.pop("execution_options")
        )

        def _parse_failed_row_count(data: object) -> int | None:
            if data is None:
                return data
            return cast(int | None, data)

        failed_row_count = _parse_failed_row_count(d.pop("failed_row_count"))

        failures = []
        _failures = d.pop("failures")
        for failures_item_data in _failures:
            failures_item = TabularOntologyProjectMaterializationRunReadFailuresItem.from_dict(failures_item_data)

            failures.append(failures_item)

        health = RunHealth.from_dict(d.pop("health"))

        id = UUID(d.pop("id"))

        def _parse_lease_expires_at(data: object) -> datetime.datetime | None:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                lease_expires_at_type_0 = datetime.datetime.fromisoformat(data)

                return lease_expires_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None, data)

        lease_expires_at = _parse_lease_expires_at(d.pop("lease_expires_at"))

        mapping_id = UUID(d.pop("mapping_id"))

        mapping_name = d.pop("mapping_name")

        project_id = UUID(d.pop("project_id"))

        def _parse_relationship_count(data: object) -> int | None:
            if data is None:
                return data
            return cast(int | None, data)

        relationship_count = _parse_relationship_count(d.pop("relationship_count"))

        def _parse_row_count(data: object) -> int | None:
            if data is None:
                return data
            return cast(int | None, data)

        row_count = _parse_row_count(d.pop("row_count"))

        rows_processed = d.pop("rows_processed")

        rows_total = d.pop("rows_total")

        schema_fingerprint = d.pop("schema_fingerprint")

        def _parse_source_transaction_id(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                source_transaction_id_type_0 = UUID(data)

                return source_transaction_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        source_transaction_id = _parse_source_transaction_id(d.pop("source_transaction_id"))

        def _parse_stage(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        stage = _parse_stage(d.pop("stage"))

        started_at = datetime.datetime.fromisoformat(d.pop("started_at"))

        status = d.pop("status")

        updated_at = datetime.datetime.fromisoformat(d.pop("updated_at"))

        def _parse_active_stage_heartbeat_at(data: object) -> datetime.datetime | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                active_stage_heartbeat_at_type_0 = datetime.datetime.fromisoformat(data)

                return active_stage_heartbeat_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None | Unset, data)

        active_stage_heartbeat_at = _parse_active_stage_heartbeat_at(d.pop("active_stage_heartbeat_at", UNSET))

        def _parse_active_stage_started_at(data: object) -> datetime.datetime | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                active_stage_started_at_type_0 = datetime.datetime.fromisoformat(data)

                return active_stage_started_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None | Unset, data)

        active_stage_started_at = _parse_active_stage_started_at(d.pop("active_stage_started_at", UNSET))

        def _parse_counts_unavailable_reason(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        counts_unavailable_reason = _parse_counts_unavailable_reason(d.pop("counts_unavailable_reason", UNSET))

        def _parse_estimated_wait_seconds(data: object) -> int | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(int | None | Unset, data)

        estimated_wait_seconds = _parse_estimated_wait_seconds(d.pop("estimated_wait_seconds", UNSET))

        def _parse_first_claimed_at(data: object) -> datetime.datetime | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                first_claimed_at_type_0 = datetime.datetime.fromisoformat(data)

                return first_claimed_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None | Unset, data)

        first_claimed_at = _parse_first_claimed_at(d.pop("first_claimed_at", UNSET))

        _phase_progress = d.pop("phase_progress", UNSET)
        phase_progress: TabularOntologyProjectMaterializationRunReadPhaseProgress | Unset
        if isinstance(_phase_progress, Unset):
            phase_progress = UNSET
        else:
            phase_progress = TabularOntologyProjectMaterializationRunReadPhaseProgress.from_dict(_phase_progress)

        def _parse_property_index(data: object) -> None | TabularOntologyPropertyIndexRunRead | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                property_index_type_0 = TabularOntologyPropertyIndexRunRead.from_dict(data)

                return property_index_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | TabularOntologyPropertyIndexRunRead | Unset, data)

        property_index = _parse_property_index(d.pop("property_index", UNSET))

        def _parse_queue_position(data: object) -> int | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(int | None | Unset, data)

        queue_position = _parse_queue_position(d.pop("queue_position", UNSET))

        def _parse_unchanged_input_of_run_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                unchanged_input_of_run_id_type_0 = UUID(data)

                return unchanged_input_of_run_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        unchanged_input_of_run_id = _parse_unchanged_input_of_run_id(d.pop("unchanged_input_of_run_id", UNSET))

        unresolved_target_count = d.pop("unresolved_target_count", UNSET)

        tabular_ontology_project_materialization_run_read = cls(
            actor_id=actor_id,
            cancel_requested_at=cancel_requested_at,
            completed_at=completed_at,
            created_at=created_at,
            datatable_id=datatable_id,
            datatable_name=datatable_name,
            entity_count=entity_count,
            error=error,
            execution_options=execution_options,
            failed_row_count=failed_row_count,
            failures=failures,
            health=health,
            id=id,
            lease_expires_at=lease_expires_at,
            mapping_id=mapping_id,
            mapping_name=mapping_name,
            project_id=project_id,
            relationship_count=relationship_count,
            row_count=row_count,
            rows_processed=rows_processed,
            rows_total=rows_total,
            schema_fingerprint=schema_fingerprint,
            source_transaction_id=source_transaction_id,
            stage=stage,
            started_at=started_at,
            status=status,
            updated_at=updated_at,
            active_stage_heartbeat_at=active_stage_heartbeat_at,
            active_stage_started_at=active_stage_started_at,
            counts_unavailable_reason=counts_unavailable_reason,
            estimated_wait_seconds=estimated_wait_seconds,
            first_claimed_at=first_claimed_at,
            phase_progress=phase_progress,
            property_index=property_index,
            queue_position=queue_position,
            unchanged_input_of_run_id=unchanged_input_of_run_id,
            unresolved_target_count=unresolved_target_count,
        )

        tabular_ontology_project_materialization_run_read.additional_properties = d
        return tabular_ontology_project_materialization_run_read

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
