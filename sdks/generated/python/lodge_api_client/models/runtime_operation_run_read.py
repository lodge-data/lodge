from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

T = TypeVar("T", bound="RuntimeOperationRunRead")


@_attrs_define
class RuntimeOperationRunRead:
    """
    Attributes:
        created_at (datetime.datetime):
        id (UUID):
        operation_type_id (UUID):
        status (str):
        updated_at (datetime.datetime):
        approved_at (datetime.datetime | None | Unset):
        error (None | str | Unset):
        executed_at (datetime.datetime | None | Unset):
        operation_display_name (None | str | Unset):
        operation_name (None | str | Unset):
    """

    created_at: datetime.datetime
    id: UUID
    operation_type_id: UUID
    status: str
    updated_at: datetime.datetime
    approved_at: datetime.datetime | None | Unset = UNSET
    error: None | str | Unset = UNSET
    executed_at: datetime.datetime | None | Unset = UNSET
    operation_display_name: None | str | Unset = UNSET
    operation_name: None | str | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        created_at = self.created_at.isoformat()

        id = str(self.id)

        operation_type_id = str(self.operation_type_id)

        status = self.status

        updated_at = self.updated_at.isoformat()

        approved_at: None | str | Unset
        if isinstance(self.approved_at, Unset):
            approved_at = UNSET
        elif isinstance(self.approved_at, datetime.datetime):
            approved_at = self.approved_at.isoformat()
        else:
            approved_at = self.approved_at

        error: None | str | Unset
        if isinstance(self.error, Unset):
            error = UNSET
        else:
            error = self.error

        executed_at: None | str | Unset
        if isinstance(self.executed_at, Unset):
            executed_at = UNSET
        elif isinstance(self.executed_at, datetime.datetime):
            executed_at = self.executed_at.isoformat()
        else:
            executed_at = self.executed_at

        operation_display_name: None | str | Unset
        if isinstance(self.operation_display_name, Unset):
            operation_display_name = UNSET
        else:
            operation_display_name = self.operation_display_name

        operation_name: None | str | Unset
        if isinstance(self.operation_name, Unset):
            operation_name = UNSET
        else:
            operation_name = self.operation_name

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "created_at": created_at,
                "id": id,
                "operation_type_id": operation_type_id,
                "status": status,
                "updated_at": updated_at,
            }
        )
        if approved_at is not UNSET:
            field_dict["approved_at"] = approved_at
        if error is not UNSET:
            field_dict["error"] = error
        if executed_at is not UNSET:
            field_dict["executed_at"] = executed_at
        if operation_display_name is not UNSET:
            field_dict["operation_display_name"] = operation_display_name
        if operation_name is not UNSET:
            field_dict["operation_name"] = operation_name

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        created_at = datetime.datetime.fromisoformat(d.pop("created_at"))

        id = UUID(d.pop("id"))

        operation_type_id = UUID(d.pop("operation_type_id"))

        status = d.pop("status")

        updated_at = datetime.datetime.fromisoformat(d.pop("updated_at"))

        def _parse_approved_at(data: object) -> datetime.datetime | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                approved_at_type_0 = datetime.datetime.fromisoformat(data)

                return approved_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None | Unset, data)

        approved_at = _parse_approved_at(d.pop("approved_at", UNSET))

        def _parse_error(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        error = _parse_error(d.pop("error", UNSET))

        def _parse_executed_at(data: object) -> datetime.datetime | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                executed_at_type_0 = datetime.datetime.fromisoformat(data)

                return executed_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None | Unset, data)

        executed_at = _parse_executed_at(d.pop("executed_at", UNSET))

        def _parse_operation_display_name(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        operation_display_name = _parse_operation_display_name(d.pop("operation_display_name", UNSET))

        def _parse_operation_name(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        operation_name = _parse_operation_name(d.pop("operation_name", UNSET))

        runtime_operation_run_read = cls(
            created_at=created_at,
            id=id,
            operation_type_id=operation_type_id,
            status=status,
            updated_at=updated_at,
            approved_at=approved_at,
            error=error,
            executed_at=executed_at,
            operation_display_name=operation_display_name,
            operation_name=operation_name,
        )

        runtime_operation_run_read.additional_properties = d
        return runtime_operation_run_read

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
