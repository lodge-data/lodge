from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, Literal, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.computed_value_operation_rerun_parameters_type_0 import ComputedValueOperationRerunParametersType0


T = TypeVar("T", bound="ComputedValueOperationRerun")


@_attrs_define
class ComputedValueOperationRerun:
    """Create a run of this operation on the target to produce the value again.

    Attributes:
        kind (Literal['operation_run']):
        operation_type_id (UUID):
        operation_type_label (str):
        operation_type_name (str):
        target_entity_id (UUID):
        parameters (ComputedValueOperationRerunParametersType0 | None | Unset): Present only when the caller may read
            operation runs.
    """

    kind: Literal["operation_run"]
    operation_type_id: UUID
    operation_type_label: str
    operation_type_name: str
    target_entity_id: UUID
    parameters: ComputedValueOperationRerunParametersType0 | None | Unset = UNSET

    def to_dict(self) -> dict[str, Any]:
        from ..models.computed_value_operation_rerun_parameters_type_0 import ComputedValueOperationRerunParametersType0  # noqa: PLC0415

        kind = self.kind

        operation_type_id = str(self.operation_type_id)

        operation_type_label = self.operation_type_label

        operation_type_name = self.operation_type_name

        target_entity_id = str(self.target_entity_id)

        parameters: dict[str, Any] | None | Unset
        if isinstance(self.parameters, Unset):
            parameters = UNSET
        elif isinstance(self.parameters, ComputedValueOperationRerunParametersType0):
            parameters = self.parameters.to_dict()
        else:
            parameters = self.parameters

        field_dict: dict[str, Any] = {}

        field_dict.update(
            {
                "kind": kind,
                "operation_type_id": operation_type_id,
                "operation_type_label": operation_type_label,
                "operation_type_name": operation_type_name,
                "target_entity_id": target_entity_id,
            }
        )
        if parameters is not UNSET:
            field_dict["parameters"] = parameters

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.computed_value_operation_rerun_parameters_type_0 import ComputedValueOperationRerunParametersType0  # noqa: PLC0415

        d = dict(src_dict)
        kind = cast(Literal["operation_run"], d.pop("kind"))
        if kind != "operation_run":
            raise ValueError(f"kind must match const 'operation_run', got '{kind}'")

        operation_type_id = UUID(d.pop("operation_type_id"))

        operation_type_label = d.pop("operation_type_label")

        operation_type_name = d.pop("operation_type_name")

        target_entity_id = UUID(d.pop("target_entity_id"))

        def _parse_parameters(data: object) -> ComputedValueOperationRerunParametersType0 | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                parameters_type_0 = ComputedValueOperationRerunParametersType0.from_dict(data)

                return parameters_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(ComputedValueOperationRerunParametersType0 | None | Unset, data)

        parameters = _parse_parameters(d.pop("parameters", UNSET))

        computed_value_operation_rerun = cls(
            kind=kind,
            operation_type_id=operation_type_id,
            operation_type_label=operation_type_label,
            operation_type_name=operation_type_name,
            target_entity_id=target_entity_id,
            parameters=parameters,
        )

        return computed_value_operation_rerun
