from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

T = TypeVar("T", bound="PlatformModelBindingRead")


@_attrs_define
class PlatformModelBindingRead:
    """
    Attributes:
        deployment_id (UUID):
        model_id (UUID):
        model_version_id (UUID):
        publication_id (UUID):
    """

    deployment_id: UUID
    model_id: UUID
    model_version_id: UUID
    publication_id: UUID
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        deployment_id = str(self.deployment_id)

        model_id = str(self.model_id)

        model_version_id = str(self.model_version_id)

        publication_id = str(self.publication_id)

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "deployment_id": deployment_id,
                "model_id": model_id,
                "model_version_id": model_version_id,
                "publication_id": publication_id,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        deployment_id = UUID(d.pop("deployment_id"))

        model_id = UUID(d.pop("model_id"))

        model_version_id = UUID(d.pop("model_version_id"))

        publication_id = UUID(d.pop("publication_id"))

        platform_model_binding_read = cls(
            deployment_id=deployment_id,
            model_id=model_id,
            model_version_id=model_version_id,
            publication_id=publication_id,
        )

        platform_model_binding_read.additional_properties = d
        return platform_model_binding_read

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
