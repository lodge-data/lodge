from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.tabular_ontology_projector_last_run_read_stage_statuses import (
        TabularOntologyProjectorLastRunReadStageStatuses,
    )


T = TypeVar("T", bound="TabularOntologyProjectorLastRunRead")


@_attrs_define
class TabularOntologyProjectorLastRunRead:
    """Compact run summary embedded in tabular projector status.

    Attributes:
        completed_at (datetime.datetime | None):
        entity_count (int | None):
        failed_row_count (int | None):
        id (UUID):
        relationship_count (int | None):
        row_count (int | None):
        started_at (datetime.datetime):
        status (str):
        counts_unavailable_reason (None | str | Unset):
        projection_run_id (None | Unset | UUID):
        projection_status (None | str | Unset):
        stage_statuses (TabularOntologyProjectorLastRunReadStageStatuses | Unset):
    """

    completed_at: datetime.datetime | None
    entity_count: int | None
    failed_row_count: int | None
    id: UUID
    relationship_count: int | None
    row_count: int | None
    started_at: datetime.datetime
    status: str
    counts_unavailable_reason: None | str | Unset = UNSET
    projection_run_id: None | Unset | UUID = UNSET
    projection_status: None | str | Unset = UNSET
    stage_statuses: TabularOntologyProjectorLastRunReadStageStatuses | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        completed_at: None | str
        if isinstance(self.completed_at, datetime.datetime):
            completed_at = self.completed_at.isoformat()
        else:
            completed_at = self.completed_at

        entity_count: int | None
        entity_count = self.entity_count

        failed_row_count: int | None
        failed_row_count = self.failed_row_count

        id = str(self.id)

        relationship_count: int | None
        relationship_count = self.relationship_count

        row_count: int | None
        row_count = self.row_count

        started_at = self.started_at.isoformat()

        status = self.status

        counts_unavailable_reason: None | str | Unset
        if isinstance(self.counts_unavailable_reason, Unset):
            counts_unavailable_reason = UNSET
        else:
            counts_unavailable_reason = self.counts_unavailable_reason

        projection_run_id: None | str | Unset
        if isinstance(self.projection_run_id, Unset):
            projection_run_id = UNSET
        elif isinstance(self.projection_run_id, UUID):
            projection_run_id = str(self.projection_run_id)
        else:
            projection_run_id = self.projection_run_id

        projection_status: None | str | Unset
        if isinstance(self.projection_status, Unset):
            projection_status = UNSET
        else:
            projection_status = self.projection_status

        stage_statuses: dict[str, Any] | Unset = UNSET
        if not isinstance(self.stage_statuses, Unset):
            stage_statuses = self.stage_statuses.to_dict()

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "completed_at": completed_at,
                "entity_count": entity_count,
                "failed_row_count": failed_row_count,
                "id": id,
                "relationship_count": relationship_count,
                "row_count": row_count,
                "started_at": started_at,
                "status": status,
            }
        )
        if counts_unavailable_reason is not UNSET:
            field_dict["counts_unavailable_reason"] = counts_unavailable_reason
        if projection_run_id is not UNSET:
            field_dict["projection_run_id"] = projection_run_id
        if projection_status is not UNSET:
            field_dict["projection_status"] = projection_status
        if stage_statuses is not UNSET:
            field_dict["stage_statuses"] = stage_statuses

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.tabular_ontology_projector_last_run_read_stage_statuses import (
            TabularOntologyProjectorLastRunReadStageStatuses,  # noqa: PLC0415
        )

        d = dict(src_dict)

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

        def _parse_entity_count(data: object) -> int | None:
            if data is None:
                return data
            return cast(int | None, data)

        entity_count = _parse_entity_count(d.pop("entity_count"))

        def _parse_failed_row_count(data: object) -> int | None:
            if data is None:
                return data
            return cast(int | None, data)

        failed_row_count = _parse_failed_row_count(d.pop("failed_row_count"))

        id = UUID(d.pop("id"))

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

        started_at = datetime.datetime.fromisoformat(d.pop("started_at"))

        status = d.pop("status")

        def _parse_counts_unavailable_reason(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        counts_unavailable_reason = _parse_counts_unavailable_reason(d.pop("counts_unavailable_reason", UNSET))

        def _parse_projection_run_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                projection_run_id_type_0 = UUID(data)

                return projection_run_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        projection_run_id = _parse_projection_run_id(d.pop("projection_run_id", UNSET))

        def _parse_projection_status(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        projection_status = _parse_projection_status(d.pop("projection_status", UNSET))

        _stage_statuses = d.pop("stage_statuses", UNSET)
        stage_statuses: TabularOntologyProjectorLastRunReadStageStatuses | Unset
        if isinstance(_stage_statuses, Unset):
            stage_statuses = UNSET
        else:
            stage_statuses = TabularOntologyProjectorLastRunReadStageStatuses.from_dict(_stage_statuses)

        tabular_ontology_projector_last_run_read = cls(
            completed_at=completed_at,
            entity_count=entity_count,
            failed_row_count=failed_row_count,
            id=id,
            relationship_count=relationship_count,
            row_count=row_count,
            started_at=started_at,
            status=status,
            counts_unavailable_reason=counts_unavailable_reason,
            projection_run_id=projection_run_id,
            projection_status=projection_status,
            stage_statuses=stage_statuses,
        )

        tabular_ontology_projector_last_run_read.additional_properties = d
        return tabular_ontology_projector_last_run_read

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
