from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.function_create_input_schema_item import FunctionCreateInputSchemaItem
    from ..models.function_create_output_schema_item import FunctionCreateOutputSchemaItem
    from ..models.function_create_settings_schema import FunctionCreateSettingsSchema


T = TypeVar("T", bound="FunctionCreate")


@_attrs_define
class FunctionCreate:
    """
    Attributes:
        name (str):
        project_id (UUID):
        source_code (str):
        description (None | str | Unset):
        input_schema (list[FunctionCreateInputSchemaItem] | Unset):
        output_schema (list[FunctionCreateOutputSchemaItem] | Unset):
        package_requirements (list[str] | Unset):
        settings_schema (FunctionCreateSettingsSchema | Unset):
    """

    name: str
    project_id: UUID
    source_code: str
    description: None | str | Unset = UNSET
    input_schema: list[FunctionCreateInputSchemaItem] | Unset = UNSET
    output_schema: list[FunctionCreateOutputSchemaItem] | Unset = UNSET
    package_requirements: list[str] | Unset = UNSET
    settings_schema: FunctionCreateSettingsSchema | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        name = self.name

        project_id = str(self.project_id)

        source_code = self.source_code

        description: None | str | Unset
        if isinstance(self.description, Unset):
            description = UNSET
        else:
            description = self.description

        input_schema: list[dict[str, Any]] | Unset = UNSET
        if not isinstance(self.input_schema, Unset):
            input_schema = []
            for input_schema_item_data in self.input_schema:
                input_schema_item = input_schema_item_data.to_dict()
                input_schema.append(input_schema_item)

        output_schema: list[dict[str, Any]] | Unset = UNSET
        if not isinstance(self.output_schema, Unset):
            output_schema = []
            for output_schema_item_data in self.output_schema:
                output_schema_item = output_schema_item_data.to_dict()
                output_schema.append(output_schema_item)

        package_requirements: list[str] | Unset = UNSET
        if not isinstance(self.package_requirements, Unset):
            package_requirements = self.package_requirements

        settings_schema: dict[str, Any] | Unset = UNSET
        if not isinstance(self.settings_schema, Unset):
            settings_schema = self.settings_schema.to_dict()

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "name": name,
                "project_id": project_id,
                "source_code": source_code,
            }
        )
        if description is not UNSET:
            field_dict["description"] = description
        if input_schema is not UNSET:
            field_dict["input_schema"] = input_schema
        if output_schema is not UNSET:
            field_dict["output_schema"] = output_schema
        if package_requirements is not UNSET:
            field_dict["package_requirements"] = package_requirements
        if settings_schema is not UNSET:
            field_dict["settings_schema"] = settings_schema

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.function_create_input_schema_item import FunctionCreateInputSchemaItem  # noqa: PLC0415
        from ..models.function_create_output_schema_item import FunctionCreateOutputSchemaItem  # noqa: PLC0415
        from ..models.function_create_settings_schema import FunctionCreateSettingsSchema  # noqa: PLC0415

        d = dict(src_dict)
        name = d.pop("name")

        project_id = UUID(d.pop("project_id"))

        source_code = d.pop("source_code")

        def _parse_description(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        description = _parse_description(d.pop("description", UNSET))

        _input_schema = d.pop("input_schema", UNSET)
        input_schema: list[FunctionCreateInputSchemaItem] | Unset = UNSET
        if _input_schema is not UNSET:
            input_schema = []
            for input_schema_item_data in _input_schema:
                input_schema_item = FunctionCreateInputSchemaItem.from_dict(input_schema_item_data)

                input_schema.append(input_schema_item)

        _output_schema = d.pop("output_schema", UNSET)
        output_schema: list[FunctionCreateOutputSchemaItem] | Unset = UNSET
        if _output_schema is not UNSET:
            output_schema = []
            for output_schema_item_data in _output_schema:
                output_schema_item = FunctionCreateOutputSchemaItem.from_dict(output_schema_item_data)

                output_schema.append(output_schema_item)

        package_requirements = cast(list[str], d.pop("package_requirements", UNSET))

        _settings_schema = d.pop("settings_schema", UNSET)
        settings_schema: FunctionCreateSettingsSchema | Unset
        if isinstance(_settings_schema, Unset):
            settings_schema = UNSET
        else:
            settings_schema = FunctionCreateSettingsSchema.from_dict(_settings_schema)

        function_create = cls(
            name=name,
            project_id=project_id,
            source_code=source_code,
            description=description,
            input_schema=input_schema,
            output_schema=output_schema,
            package_requirements=package_requirements,
            settings_schema=settings_schema,
        )

        function_create.additional_properties = d
        return function_create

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
