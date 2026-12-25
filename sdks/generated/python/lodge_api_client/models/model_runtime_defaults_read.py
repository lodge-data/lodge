from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.model_runtime_defaults_read_compute_scope_type_0 import ModelRuntimeDefaultsReadComputeScopeType0
from ..models.model_runtime_defaults_read_serving_scope_type_0 import ModelRuntimeDefaultsReadServingScopeType0

T = TypeVar("T", bound="ModelRuntimeDefaultsRead")


@_attrs_define
class ModelRuntimeDefaultsRead:
    """
    Attributes:
        compute_profile_id (None | UUID):
        compute_scope (ModelRuntimeDefaultsReadComputeScopeType0 | None):
        serving_profile_id (None | UUID):
        serving_scope (ModelRuntimeDefaultsReadServingScopeType0 | None):
    """

    compute_profile_id: None | UUID
    compute_scope: ModelRuntimeDefaultsReadComputeScopeType0 | None
    serving_profile_id: None | UUID
    serving_scope: ModelRuntimeDefaultsReadServingScopeType0 | None
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        compute_profile_id: None | str
        if isinstance(self.compute_profile_id, UUID):
            compute_profile_id = str(self.compute_profile_id)
        else:
            compute_profile_id = self.compute_profile_id

        compute_scope: None | str
        if isinstance(self.compute_scope, ModelRuntimeDefaultsReadComputeScopeType0):
            compute_scope = self.compute_scope.value
        else:
            compute_scope = self.compute_scope

        serving_profile_id: None | str
        if isinstance(self.serving_profile_id, UUID):
            serving_profile_id = str(self.serving_profile_id)
        else:
            serving_profile_id = self.serving_profile_id

        serving_scope: None | str
        if isinstance(self.serving_scope, ModelRuntimeDefaultsReadServingScopeType0):
            serving_scope = self.serving_scope.value
        else:
            serving_scope = self.serving_scope

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "compute_profile_id": compute_profile_id,
                "compute_scope": compute_scope,
                "serving_profile_id": serving_profile_id,
                "serving_scope": serving_scope,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)

        def _parse_compute_profile_id(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                compute_profile_id_type_0 = UUID(data)

                return compute_profile_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        compute_profile_id = _parse_compute_profile_id(d.pop("compute_profile_id"))

        def _parse_compute_scope(data: object) -> ModelRuntimeDefaultsReadComputeScopeType0 | None:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                compute_scope_type_0 = ModelRuntimeDefaultsReadComputeScopeType0(data)

                return compute_scope_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(ModelRuntimeDefaultsReadComputeScopeType0 | None, data)

        compute_scope = _parse_compute_scope(d.pop("compute_scope"))

        def _parse_serving_profile_id(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                serving_profile_id_type_0 = UUID(data)

                return serving_profile_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        serving_profile_id = _parse_serving_profile_id(d.pop("serving_profile_id"))

        def _parse_serving_scope(data: object) -> ModelRuntimeDefaultsReadServingScopeType0 | None:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                serving_scope_type_0 = ModelRuntimeDefaultsReadServingScopeType0(data)

                return serving_scope_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(ModelRuntimeDefaultsReadServingScopeType0 | None, data)

        serving_scope = _parse_serving_scope(d.pop("serving_scope"))

        model_runtime_defaults_read = cls(
            compute_profile_id=compute_profile_id,
            compute_scope=compute_scope,
            serving_profile_id=serving_profile_id,
            serving_scope=serving_scope,
        )

        model_runtime_defaults_read.additional_properties = d
        return model_runtime_defaults_read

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
