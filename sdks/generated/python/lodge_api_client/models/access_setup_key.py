from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

if TYPE_CHECKING:
    from ..models.access_key_record import AccessKeyRecord


T = TypeVar("T", bound="AccessSetupKey")


@_attrs_define
class AccessSetupKey:
    """
    Attributes:
        id (UUID):
        name (str):
        record (AccessKeyRecord | None):
        sealed (bool):
        value (str):
    """

    id: UUID
    name: str
    record: AccessKeyRecord | None
    sealed: bool
    value: str
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.access_key_record import AccessKeyRecord  # noqa: PLC0415

        id = str(self.id)

        name = self.name

        record: dict[str, Any] | None
        if isinstance(self.record, AccessKeyRecord):
            record = self.record.to_dict()
        else:
            record = self.record

        sealed = self.sealed

        value = self.value

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "id": id,
                "name": name,
                "record": record,
                "sealed": sealed,
                "value": value,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.access_key_record import AccessKeyRecord  # noqa: PLC0415

        d = dict(src_dict)
        id = UUID(d.pop("id"))

        name = d.pop("name")

        def _parse_record(data: object) -> AccessKeyRecord | None:
            if data is None:
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                record_type_0 = AccessKeyRecord.from_dict(data)

                return record_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(AccessKeyRecord | None, data)

        record = _parse_record(d.pop("record"))

        sealed = d.pop("sealed")

        value = d.pop("value")

        access_setup_key = cls(
            id=id,
            name=name,
            record=record,
            sealed=sealed,
            value=value,
        )

        access_setup_key.additional_properties = d
        return access_setup_key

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
