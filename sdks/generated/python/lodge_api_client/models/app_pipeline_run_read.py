from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

if TYPE_CHECKING:
    from ..models.app_pipeline_node_read import AppPipelineNodeRead
    from ..models.app_pipeline_run_read_inputs_type_0 import AppPipelineRunReadInputsType0


T = TypeVar("T", bound="AppPipelineRunRead")


@_attrs_define
class AppPipelineRunRead:
    """
    Attributes:
        cancel_requested (bool):
        created_at (datetime.datetime):
        definition_id (UUID):
        error (None | str):
        id (UUID):
        inputs (AppPipelineRunReadInputsType0 | None):
        nodes (list[AppPipelineNodeRead]):
        status (str):
    """

    cancel_requested: bool
    created_at: datetime.datetime
    definition_id: UUID
    error: None | str
    id: UUID
    inputs: AppPipelineRunReadInputsType0 | None
    nodes: list[AppPipelineNodeRead]
    status: str
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.app_pipeline_run_read_inputs_type_0 import AppPipelineRunReadInputsType0  # noqa: PLC0415

        cancel_requested = self.cancel_requested

        created_at = self.created_at.isoformat()

        definition_id = str(self.definition_id)

        error: None | str
        error = self.error

        id = str(self.id)

        inputs: dict[str, Any] | None
        if isinstance(self.inputs, AppPipelineRunReadInputsType0):
            inputs = self.inputs.to_dict()
        else:
            inputs = self.inputs

        nodes = []
        for nodes_item_data in self.nodes:
            nodes_item = nodes_item_data.to_dict()
            nodes.append(nodes_item)

        status = self.status

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "cancel_requested": cancel_requested,
                "created_at": created_at,
                "definition_id": definition_id,
                "error": error,
                "id": id,
                "inputs": inputs,
                "nodes": nodes,
                "status": status,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.app_pipeline_node_read import AppPipelineNodeRead  # noqa: PLC0415
        from ..models.app_pipeline_run_read_inputs_type_0 import AppPipelineRunReadInputsType0  # noqa: PLC0415

        d = dict(src_dict)
        cancel_requested = d.pop("cancel_requested")

        created_at = datetime.datetime.fromisoformat(d.pop("created_at"))

        definition_id = UUID(d.pop("definition_id"))

        def _parse_error(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        error = _parse_error(d.pop("error"))

        id = UUID(d.pop("id"))

        def _parse_inputs(data: object) -> AppPipelineRunReadInputsType0 | None:
            if data is None:
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                inputs_type_0 = AppPipelineRunReadInputsType0.from_dict(data)

                return inputs_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(AppPipelineRunReadInputsType0 | None, data)

        inputs = _parse_inputs(d.pop("inputs"))

        nodes = []
        _nodes = d.pop("nodes")
        for nodes_item_data in _nodes:
            nodes_item = AppPipelineNodeRead.from_dict(nodes_item_data)

            nodes.append(nodes_item)

        status = d.pop("status")

        app_pipeline_run_read = cls(
            cancel_requested=cancel_requested,
            created_at=created_at,
            definition_id=definition_id,
            error=error,
            id=id,
            inputs=inputs,
            nodes=nodes,
            status=status,
        )

        app_pipeline_run_read.additional_properties = d
        return app_pipeline_run_read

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
