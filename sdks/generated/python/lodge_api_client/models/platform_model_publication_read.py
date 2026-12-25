from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.platform_model_publication_read_role import PlatformModelPublicationReadRole

T = TypeVar("T", bound="PlatformModelPublicationRead")


@_attrs_define
class PlatformModelPublicationRead:
    """
    Attributes:
        artifact_sha256 (str):
        available (bool):
        certification_eligible (bool):
        id (UUID):
        name (str):
        permitted_serving_profile_ids (list[UUID]):
        role (PlatformModelPublicationReadRole):
        runtime_kind (str):
        unavailable_reason (None | str):
    """

    artifact_sha256: str
    available: bool
    certification_eligible: bool
    id: UUID
    name: str
    permitted_serving_profile_ids: list[UUID]
    role: PlatformModelPublicationReadRole
    runtime_kind: str
    unavailable_reason: None | str
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        artifact_sha256 = self.artifact_sha256

        available = self.available

        certification_eligible = self.certification_eligible

        id = str(self.id)

        name = self.name

        permitted_serving_profile_ids = []
        for permitted_serving_profile_ids_item_data in self.permitted_serving_profile_ids:
            permitted_serving_profile_ids_item = str(permitted_serving_profile_ids_item_data)
            permitted_serving_profile_ids.append(permitted_serving_profile_ids_item)

        role = self.role.value

        runtime_kind = self.runtime_kind

        unavailable_reason: None | str
        unavailable_reason = self.unavailable_reason

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "artifact_sha256": artifact_sha256,
                "available": available,
                "certification_eligible": certification_eligible,
                "id": id,
                "name": name,
                "permitted_serving_profile_ids": permitted_serving_profile_ids,
                "role": role,
                "runtime_kind": runtime_kind,
                "unavailable_reason": unavailable_reason,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        artifact_sha256 = d.pop("artifact_sha256")

        available = d.pop("available")

        certification_eligible = d.pop("certification_eligible")

        id = UUID(d.pop("id"))

        name = d.pop("name")

        permitted_serving_profile_ids = []
        _permitted_serving_profile_ids = d.pop("permitted_serving_profile_ids")
        for permitted_serving_profile_ids_item_data in _permitted_serving_profile_ids:
            permitted_serving_profile_ids_item = UUID(permitted_serving_profile_ids_item_data)

            permitted_serving_profile_ids.append(permitted_serving_profile_ids_item)

        role = PlatformModelPublicationReadRole(d.pop("role"))

        runtime_kind = d.pop("runtime_kind")

        def _parse_unavailable_reason(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        unavailable_reason = _parse_unavailable_reason(d.pop("unavailable_reason"))

        platform_model_publication_read = cls(
            artifact_sha256=artifact_sha256,
            available=available,
            certification_eligible=certification_eligible,
            id=id,
            name=name,
            permitted_serving_profile_ids=permitted_serving_profile_ids,
            role=role,
            runtime_kind=runtime_kind,
            unavailable_reason=unavailable_reason,
        )

        platform_model_publication_read.additional_properties = d
        return platform_model_publication_read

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
