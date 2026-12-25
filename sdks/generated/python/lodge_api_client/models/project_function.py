from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

if TYPE_CHECKING:
    from ..models.function_package_request import FunctionPackageRequest
    from ..models.project_function_input_schema_item import ProjectFunctionInputSchemaItem
    from ..models.project_function_output_schema_item import ProjectFunctionOutputSchemaItem
    from ..models.project_function_settings_schema import ProjectFunctionSettingsSchema


T = TypeVar("T", bound="ProjectFunction")


@_attrs_define
class ProjectFunction:
    """A project function: its contract, source, and package access state.

    Attributes:
        created_at (datetime.datetime):
        description (None | str):
        id (UUID): On a checked-out branch, edits fork the function and return the copy's id.
        input_schema (list[ProjectFunctionInputSchemaItem]):
        name (str):
        output_schema (list[ProjectFunctionOutputSchemaItem]):
        package_requests (list[FunctionPackageRequest]): Access requests matching package_requirements, in requirement
            order.
        package_requirements (list[str]):
        settings_schema (ProjectFunctionSettingsSchema):
        source_code (str):
        updated_at (datetime.datetime):
    """

    created_at: datetime.datetime
    description: None | str
    id: UUID
    input_schema: list[ProjectFunctionInputSchemaItem]
    name: str
    output_schema: list[ProjectFunctionOutputSchemaItem]
    package_requests: list[FunctionPackageRequest]
    package_requirements: list[str]
    settings_schema: ProjectFunctionSettingsSchema
    source_code: str
    updated_at: datetime.datetime
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        created_at = self.created_at.isoformat()

        description: None | str
        description = self.description

        id = str(self.id)

        input_schema = []
        for input_schema_item_data in self.input_schema:
            input_schema_item = input_schema_item_data.to_dict()
            input_schema.append(input_schema_item)

        name = self.name

        output_schema = []
        for output_schema_item_data in self.output_schema:
            output_schema_item = output_schema_item_data.to_dict()
            output_schema.append(output_schema_item)

        package_requests = []
        for package_requests_item_data in self.package_requests:
            package_requests_item = package_requests_item_data.to_dict()
            package_requests.append(package_requests_item)

        package_requirements = self.package_requirements

        settings_schema = self.settings_schema.to_dict()

        source_code = self.source_code

        updated_at = self.updated_at.isoformat()

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "created_at": created_at,
                "description": description,
                "id": id,
                "input_schema": input_schema,
                "name": name,
                "output_schema": output_schema,
                "package_requests": package_requests,
                "package_requirements": package_requirements,
                "settings_schema": settings_schema,
                "source_code": source_code,
                "updated_at": updated_at,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.function_package_request import FunctionPackageRequest  # noqa: PLC0415
        from ..models.project_function_input_schema_item import ProjectFunctionInputSchemaItem  # noqa: PLC0415
        from ..models.project_function_output_schema_item import ProjectFunctionOutputSchemaItem  # noqa: PLC0415
        from ..models.project_function_settings_schema import ProjectFunctionSettingsSchema  # noqa: PLC0415

        d = dict(src_dict)
        created_at = datetime.datetime.fromisoformat(d.pop("created_at"))

        def _parse_description(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        description = _parse_description(d.pop("description"))

        id = UUID(d.pop("id"))

        input_schema = []
        _input_schema = d.pop("input_schema")
        for input_schema_item_data in _input_schema:
            input_schema_item = ProjectFunctionInputSchemaItem.from_dict(input_schema_item_data)

            input_schema.append(input_schema_item)

        name = d.pop("name")

        output_schema = []
        _output_schema = d.pop("output_schema")
        for output_schema_item_data in _output_schema:
            output_schema_item = ProjectFunctionOutputSchemaItem.from_dict(output_schema_item_data)

            output_schema.append(output_schema_item)

        package_requests = []
        _package_requests = d.pop("package_requests")
        for package_requests_item_data in _package_requests:
            package_requests_item = FunctionPackageRequest.from_dict(package_requests_item_data)

            package_requests.append(package_requests_item)

        package_requirements = cast(list[str], d.pop("package_requirements"))

        settings_schema = ProjectFunctionSettingsSchema.from_dict(d.pop("settings_schema"))

        source_code = d.pop("source_code")

        updated_at = datetime.datetime.fromisoformat(d.pop("updated_at"))

        project_function = cls(
            created_at=created_at,
            description=description,
            id=id,
            input_schema=input_schema,
            name=name,
            output_schema=output_schema,
            package_requests=package_requests,
            package_requirements=package_requirements,
            settings_schema=settings_schema,
            source_code=source_code,
            updated_at=updated_at,
        )

        project_function.additional_properties = d
        return project_function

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
