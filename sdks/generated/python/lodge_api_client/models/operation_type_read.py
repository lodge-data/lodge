from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

if TYPE_CHECKING:
    from ..models.operation_type_read_adapter_config import OperationTypeReadAdapterConfig
    from ..models.operation_type_read_approval_policy import OperationTypeReadApprovalPolicy
    from ..models.operation_type_read_effect_schema import OperationTypeReadEffectSchema
    from ..models.operation_type_read_parameter_schema import OperationTypeReadParameterSchema


T = TypeVar("T", bound="OperationTypeRead")


@_attrs_define
class OperationTypeRead:
    """
    Attributes:
        adapter_config (OperationTypeReadAdapterConfig):
        allowed_source_states (list[str]):
        approval_policy (OperationTypeReadApprovalPolicy):
        created_at (datetime.datetime):
        created_by (None | UUID):
        description (None | str):
        display_name (str):
        effect_schema (OperationTypeReadEffectSchema):
        execution_adapter (str):
        id (UUID):
        name (str):
        parameter_schema (OperationTypeReadParameterSchema):
        project_id (UUID):
        resulting_state (None | str):
        side_effect_kind (str):
        status (str):
        target_entity_type (str):
        updated_at (datetime.datetime):
    """

    adapter_config: OperationTypeReadAdapterConfig
    allowed_source_states: list[str]
    approval_policy: OperationTypeReadApprovalPolicy
    created_at: datetime.datetime
    created_by: None | UUID
    description: None | str
    display_name: str
    effect_schema: OperationTypeReadEffectSchema
    execution_adapter: str
    id: UUID
    name: str
    parameter_schema: OperationTypeReadParameterSchema
    project_id: UUID
    resulting_state: None | str
    side_effect_kind: str
    status: str
    target_entity_type: str
    updated_at: datetime.datetime
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        adapter_config = self.adapter_config.to_dict()

        allowed_source_states = self.allowed_source_states

        approval_policy = self.approval_policy.to_dict()

        created_at = self.created_at.isoformat()

        created_by: None | str
        if isinstance(self.created_by, UUID):
            created_by = str(self.created_by)
        else:
            created_by = self.created_by

        description: None | str
        description = self.description

        display_name = self.display_name

        effect_schema = self.effect_schema.to_dict()

        execution_adapter = self.execution_adapter

        id = str(self.id)

        name = self.name

        parameter_schema = self.parameter_schema.to_dict()

        project_id = str(self.project_id)

        resulting_state: None | str
        resulting_state = self.resulting_state

        side_effect_kind = self.side_effect_kind

        status = self.status

        target_entity_type = self.target_entity_type

        updated_at = self.updated_at.isoformat()

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "adapter_config": adapter_config,
                "allowed_source_states": allowed_source_states,
                "approval_policy": approval_policy,
                "created_at": created_at,
                "created_by": created_by,
                "description": description,
                "display_name": display_name,
                "effect_schema": effect_schema,
                "execution_adapter": execution_adapter,
                "id": id,
                "name": name,
                "parameter_schema": parameter_schema,
                "project_id": project_id,
                "resulting_state": resulting_state,
                "side_effect_kind": side_effect_kind,
                "status": status,
                "target_entity_type": target_entity_type,
                "updated_at": updated_at,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.operation_type_read_adapter_config import OperationTypeReadAdapterConfig  # noqa: PLC0415
        from ..models.operation_type_read_approval_policy import OperationTypeReadApprovalPolicy  # noqa: PLC0415
        from ..models.operation_type_read_effect_schema import OperationTypeReadEffectSchema  # noqa: PLC0415
        from ..models.operation_type_read_parameter_schema import OperationTypeReadParameterSchema  # noqa: PLC0415

        d = dict(src_dict)
        adapter_config = OperationTypeReadAdapterConfig.from_dict(d.pop("adapter_config"))

        allowed_source_states = cast(list[str], d.pop("allowed_source_states"))

        approval_policy = OperationTypeReadApprovalPolicy.from_dict(d.pop("approval_policy"))

        created_at = datetime.datetime.fromisoformat(d.pop("created_at"))

        def _parse_created_by(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                created_by_type_0 = UUID(data)

                return created_by_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        created_by = _parse_created_by(d.pop("created_by"))

        def _parse_description(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        description = _parse_description(d.pop("description"))

        display_name = d.pop("display_name")

        effect_schema = OperationTypeReadEffectSchema.from_dict(d.pop("effect_schema"))

        execution_adapter = d.pop("execution_adapter")

        id = UUID(d.pop("id"))

        name = d.pop("name")

        parameter_schema = OperationTypeReadParameterSchema.from_dict(d.pop("parameter_schema"))

        project_id = UUID(d.pop("project_id"))

        def _parse_resulting_state(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        resulting_state = _parse_resulting_state(d.pop("resulting_state"))

        side_effect_kind = d.pop("side_effect_kind")

        status = d.pop("status")

        target_entity_type = d.pop("target_entity_type")

        updated_at = datetime.datetime.fromisoformat(d.pop("updated_at"))

        operation_type_read = cls(
            adapter_config=adapter_config,
            allowed_source_states=allowed_source_states,
            approval_policy=approval_policy,
            created_at=created_at,
            created_by=created_by,
            description=description,
            display_name=display_name,
            effect_schema=effect_schema,
            execution_adapter=execution_adapter,
            id=id,
            name=name,
            parameter_schema=parameter_schema,
            project_id=project_id,
            resulting_state=resulting_state,
            side_effect_kind=side_effect_kind,
            status=status,
            target_entity_type=target_entity_type,
            updated_at=updated_at,
        )

        operation_type_read.additional_properties = d
        return operation_type_read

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
