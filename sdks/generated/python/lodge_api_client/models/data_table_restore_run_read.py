from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

if TYPE_CHECKING:
    from ..models.data_table_restore_run_read_progress import DataTableRestoreRunReadProgress


T = TypeVar("T", bound="DataTableRestoreRunRead")


@_attrs_define
class DataTableRestoreRunRead:
    """
    Attributes:
        cancel_requested (bool):
        completed_at (datetime.datetime | None):
        created_at (datetime.datetime):
        datatable_id (UUID):
        error_text (None | str):
        id (UUID):
        progress (DataTableRestoreRunReadProgress):
        project_id (UUID):
        restored_transaction_id (None | UUID):
        source_transaction_id (UUID):
        started_at (datetime.datetime | None):
        status (str):
        updated_at (datetime.datetime):
    """

    cancel_requested: bool
    completed_at: datetime.datetime | None
    created_at: datetime.datetime
    datatable_id: UUID
    error_text: None | str
    id: UUID
    progress: DataTableRestoreRunReadProgress
    project_id: UUID
    restored_transaction_id: None | UUID
    source_transaction_id: UUID
    started_at: datetime.datetime | None
    status: str
    updated_at: datetime.datetime
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        cancel_requested = self.cancel_requested

        completed_at: None | str
        if isinstance(self.completed_at, datetime.datetime):
            completed_at = self.completed_at.isoformat()
        else:
            completed_at = self.completed_at

        created_at = self.created_at.isoformat()

        datatable_id = str(self.datatable_id)

        error_text: None | str
        error_text = self.error_text

        id = str(self.id)

        progress = self.progress.to_dict()

        project_id = str(self.project_id)

        restored_transaction_id: None | str
        if isinstance(self.restored_transaction_id, UUID):
            restored_transaction_id = str(self.restored_transaction_id)
        else:
            restored_transaction_id = self.restored_transaction_id

        source_transaction_id = str(self.source_transaction_id)

        started_at: None | str
        if isinstance(self.started_at, datetime.datetime):
            started_at = self.started_at.isoformat()
        else:
            started_at = self.started_at

        status = self.status

        updated_at = self.updated_at.isoformat()

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "cancel_requested": cancel_requested,
                "completed_at": completed_at,
                "created_at": created_at,
                "datatable_id": datatable_id,
                "error_text": error_text,
                "id": id,
                "progress": progress,
                "project_id": project_id,
                "restored_transaction_id": restored_transaction_id,
                "source_transaction_id": source_transaction_id,
                "started_at": started_at,
                "status": status,
                "updated_at": updated_at,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.data_table_restore_run_read_progress import DataTableRestoreRunReadProgress  # noqa: PLC0415

        d = dict(src_dict)
        cancel_requested = d.pop("cancel_requested")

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

        def _parse_error_text(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        error_text = _parse_error_text(d.pop("error_text"))

        id = UUID(d.pop("id"))

        progress = DataTableRestoreRunReadProgress.from_dict(d.pop("progress"))

        project_id = UUID(d.pop("project_id"))

        def _parse_restored_transaction_id(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                restored_transaction_id_type_0 = UUID(data)

                return restored_transaction_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        restored_transaction_id = _parse_restored_transaction_id(d.pop("restored_transaction_id"))

        source_transaction_id = UUID(d.pop("source_transaction_id"))

        def _parse_started_at(data: object) -> datetime.datetime | None:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                started_at_type_0 = datetime.datetime.fromisoformat(data)

                return started_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None, data)

        started_at = _parse_started_at(d.pop("started_at"))

        status = d.pop("status")

        updated_at = datetime.datetime.fromisoformat(d.pop("updated_at"))

        data_table_restore_run_read = cls(
            cancel_requested=cancel_requested,
            completed_at=completed_at,
            created_at=created_at,
            datatable_id=datatable_id,
            error_text=error_text,
            id=id,
            progress=progress,
            project_id=project_id,
            restored_transaction_id=restored_transaction_id,
            source_transaction_id=source_transaction_id,
            started_at=started_at,
            status=status,
            updated_at=updated_at,
        )

        data_table_restore_run_read.additional_properties = d
        return data_table_restore_run_read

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
