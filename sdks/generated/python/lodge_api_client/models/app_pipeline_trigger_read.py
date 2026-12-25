from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

if TYPE_CHECKING:
    from ..models.app_pipeline_trigger_read_input_schema import AppPipelineTriggerReadInputSchema


T = TypeVar("T", bound="AppPipelineTriggerRead")


@_attrs_define
class AppPipelineTriggerRead:
    """
    Attributes:
        definition_id (UUID):
        input_schema (AppPipelineTriggerReadInputSchema):
        name (str):
        trigger_key (str):
    """

    definition_id: UUID
    input_schema: AppPipelineTriggerReadInputSchema
    name: str
    trigger_key: str
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        definition_id = str(self.definition_id)

        input_schema = self.input_schema.to_dict()

        name = self.name

        trigger_key = self.trigger_key

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "definition_id": definition_id,
                "input_schema": input_schema,
                "name": name,
                "trigger_key": trigger_key,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.app_pipeline_trigger_read_input_schema import AppPipelineTriggerReadInputSchema  # noqa: PLC0415

        d = dict(src_dict)
        definition_id = UUID(d.pop("definition_id"))

        input_schema = AppPipelineTriggerReadInputSchema.from_dict(d.pop("input_schema"))

        name = d.pop("name")

        trigger_key = d.pop("trigger_key")

        app_pipeline_trigger_read = cls(
            definition_id=definition_id,
            input_schema=input_schema,
            name=name,
            trigger_key=trigger_key,
        )

        app_pipeline_trigger_read.additional_properties = d
        return app_pipeline_trigger_read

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
