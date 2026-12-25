from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.function_dry_run_request_inputs_item import FunctionDryRunRequestInputsItem
    from ..models.function_dry_run_request_settings import FunctionDryRunRequestSettings


T = TypeVar("T", bound="FunctionDryRunRequest")


@_attrs_define
class FunctionDryRunRequest:
    """
    Attributes:
        inputs (list[FunctionDryRunRequestInputsItem] | Unset):
        settings (FunctionDryRunRequestSettings | Unset):
        source_code (None | str | Unset):
    """

    inputs: list[FunctionDryRunRequestInputsItem] | Unset = UNSET
    settings: FunctionDryRunRequestSettings | Unset = UNSET
    source_code: None | str | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        inputs: list[dict[str, Any]] | Unset = UNSET
        if not isinstance(self.inputs, Unset):
            inputs = []
            for inputs_item_data in self.inputs:
                inputs_item = inputs_item_data.to_dict()
                inputs.append(inputs_item)

        settings: dict[str, Any] | Unset = UNSET
        if not isinstance(self.settings, Unset):
            settings = self.settings.to_dict()

        source_code: None | str | Unset
        if isinstance(self.source_code, Unset):
            source_code = UNSET
        else:
            source_code = self.source_code

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update({})
        if inputs is not UNSET:
            field_dict["inputs"] = inputs
        if settings is not UNSET:
            field_dict["settings"] = settings
        if source_code is not UNSET:
            field_dict["source_code"] = source_code

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.function_dry_run_request_inputs_item import FunctionDryRunRequestInputsItem  # noqa: PLC0415
        from ..models.function_dry_run_request_settings import FunctionDryRunRequestSettings  # noqa: PLC0415

        d = dict(src_dict)
        _inputs = d.pop("inputs", UNSET)
        inputs: list[FunctionDryRunRequestInputsItem] | Unset = UNSET
        if _inputs is not UNSET:
            inputs = []
            for inputs_item_data in _inputs:
                inputs_item = FunctionDryRunRequestInputsItem.from_dict(inputs_item_data)

                inputs.append(inputs_item)

        _settings = d.pop("settings", UNSET)
        settings: FunctionDryRunRequestSettings | Unset
        if isinstance(_settings, Unset):
            settings = UNSET
        else:
            settings = FunctionDryRunRequestSettings.from_dict(_settings)

        def _parse_source_code(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        source_code = _parse_source_code(d.pop("source_code", UNSET))

        function_dry_run_request = cls(
            inputs=inputs,
            settings=settings,
            source_code=source_code,
        )

        function_dry_run_request.additional_properties = d
        return function_dry_run_request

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
