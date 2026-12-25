from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

T = TypeVar("T", bound="OperationalRuleFiringRead")


@_attrs_define
class OperationalRuleFiringRead:
    """
    Attributes:
        id (UUID):
        occurrence_key (str):
        retry_count (int):
        rule_id (UUID):
        status (str):
        created_at (datetime.datetime | None | Unset):
        entity_id (None | Unset | UUID):
        error (None | str | Unset):
        operation_run_id (None | Unset | UUID):
    """

    id: UUID
    occurrence_key: str
    retry_count: int
    rule_id: UUID
    status: str
    created_at: datetime.datetime | None | Unset = UNSET
    entity_id: None | Unset | UUID = UNSET
    error: None | str | Unset = UNSET
    operation_run_id: None | Unset | UUID = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        id = str(self.id)

        occurrence_key = self.occurrence_key

        retry_count = self.retry_count

        rule_id = str(self.rule_id)

        status = self.status

        created_at: None | str | Unset
        if isinstance(self.created_at, Unset):
            created_at = UNSET
        elif isinstance(self.created_at, datetime.datetime):
            created_at = self.created_at.isoformat()
        else:
            created_at = self.created_at

        entity_id: None | str | Unset
        if isinstance(self.entity_id, Unset):
            entity_id = UNSET
        elif isinstance(self.entity_id, UUID):
            entity_id = str(self.entity_id)
        else:
            entity_id = self.entity_id

        error: None | str | Unset
        if isinstance(self.error, Unset):
            error = UNSET
        else:
            error = self.error

        operation_run_id: None | str | Unset
        if isinstance(self.operation_run_id, Unset):
            operation_run_id = UNSET
        elif isinstance(self.operation_run_id, UUID):
            operation_run_id = str(self.operation_run_id)
        else:
            operation_run_id = self.operation_run_id

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "id": id,
                "occurrence_key": occurrence_key,
                "retry_count": retry_count,
                "rule_id": rule_id,
                "status": status,
            }
        )
        if created_at is not UNSET:
            field_dict["created_at"] = created_at
        if entity_id is not UNSET:
            field_dict["entity_id"] = entity_id
        if error is not UNSET:
            field_dict["error"] = error
        if operation_run_id is not UNSET:
            field_dict["operation_run_id"] = operation_run_id

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        id = UUID(d.pop("id"))

        occurrence_key = d.pop("occurrence_key")

        retry_count = d.pop("retry_count")

        rule_id = UUID(d.pop("rule_id"))

        status = d.pop("status")

        def _parse_created_at(data: object) -> datetime.datetime | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                created_at_type_0 = datetime.datetime.fromisoformat(data)

                return created_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None | Unset, data)

        created_at = _parse_created_at(d.pop("created_at", UNSET))

        def _parse_entity_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                entity_id_type_0 = UUID(data)

                return entity_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        entity_id = _parse_entity_id(d.pop("entity_id", UNSET))

        def _parse_error(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        error = _parse_error(d.pop("error", UNSET))

        def _parse_operation_run_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                operation_run_id_type_0 = UUID(data)

                return operation_run_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        operation_run_id = _parse_operation_run_id(d.pop("operation_run_id", UNSET))

        operational_rule_firing_read = cls(
            id=id,
            occurrence_key=occurrence_key,
            retry_count=retry_count,
            rule_id=rule_id,
            status=status,
            created_at=created_at,
            entity_id=entity_id,
            error=error,
            operation_run_id=operation_run_id,
        )

        operational_rule_firing_read.additional_properties = d
        return operational_rule_firing_read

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
