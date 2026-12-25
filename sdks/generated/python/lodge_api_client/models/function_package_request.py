from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

T = TypeVar("T", bound="FunctionPackageRequest")


@_attrs_define
class FunctionPackageRequest:
    """An access request for one package a function's source imports.

    Attributes:
        id (UUID):
        package_name (str):
        reviewed_at (datetime.datetime | None):
        reviewed_by (None | UUID):
        status (str): "requested", "approved", or "denied".
        version_specifier (None | str):
    """

    id: UUID
    package_name: str
    reviewed_at: datetime.datetime | None
    reviewed_by: None | UUID
    status: str
    version_specifier: None | str
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        id = str(self.id)

        package_name = self.package_name

        reviewed_at: None | str
        if isinstance(self.reviewed_at, datetime.datetime):
            reviewed_at = self.reviewed_at.isoformat()
        else:
            reviewed_at = self.reviewed_at

        reviewed_by: None | str
        if isinstance(self.reviewed_by, UUID):
            reviewed_by = str(self.reviewed_by)
        else:
            reviewed_by = self.reviewed_by

        status = self.status

        version_specifier: None | str
        version_specifier = self.version_specifier

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "id": id,
                "package_name": package_name,
                "reviewed_at": reviewed_at,
                "reviewed_by": reviewed_by,
                "status": status,
                "version_specifier": version_specifier,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        id = UUID(d.pop("id"))

        package_name = d.pop("package_name")

        def _parse_reviewed_at(data: object) -> datetime.datetime | None:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                reviewed_at_type_0 = datetime.datetime.fromisoformat(data)

                return reviewed_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None, data)

        reviewed_at = _parse_reviewed_at(d.pop("reviewed_at"))

        def _parse_reviewed_by(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                reviewed_by_type_0 = UUID(data)

                return reviewed_by_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        reviewed_by = _parse_reviewed_by(d.pop("reviewed_by"))

        status = d.pop("status")

        def _parse_version_specifier(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        version_specifier = _parse_version_specifier(d.pop("version_specifier"))

        function_package_request = cls(
            id=id,
            package_name=package_name,
            reviewed_at=reviewed_at,
            reviewed_by=reviewed_by,
            status=status,
            version_specifier=version_specifier,
        )

        function_package_request.additional_properties = d
        return function_package_request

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
