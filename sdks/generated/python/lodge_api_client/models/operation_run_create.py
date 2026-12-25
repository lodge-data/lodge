from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.operation_run_create_parameters import OperationRunCreateParameters
    from ..models.operation_run_create_source_refs_item import OperationRunCreateSourceRefsItem


T = TypeVar("T", bound="OperationRunCreate")


@_attrs_define
class OperationRunCreate:
    """
    Attributes:
        operation_type_id (UUID):
        target_entity_id (UUID):
        connector_id (None | Unset | UUID):
        execute (bool | Unset): Execute the run in the same request when its policy approves it on creation. Needs
            operation.run.execute, like the execute route; a run that needs approval is returned pending as usual. Default:
            False.
        parameters (OperationRunCreateParameters | Unset):
        proposed_by_kind (str | Unset):  Default: 'user'.
        source_refs (list[OperationRunCreateSourceRefsItem] | Unset):
    """

    operation_type_id: UUID
    target_entity_id: UUID
    connector_id: None | Unset | UUID = UNSET
    execute: bool | Unset = False
    parameters: OperationRunCreateParameters | Unset = UNSET
    proposed_by_kind: str | Unset = "user"
    source_refs: list[OperationRunCreateSourceRefsItem] | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        operation_type_id = str(self.operation_type_id)

        target_entity_id = str(self.target_entity_id)

        connector_id: None | str | Unset
        if isinstance(self.connector_id, Unset):
            connector_id = UNSET
        elif isinstance(self.connector_id, UUID):
            connector_id = str(self.connector_id)
        else:
            connector_id = self.connector_id

        execute = self.execute

        parameters: dict[str, Any] | Unset = UNSET
        if not isinstance(self.parameters, Unset):
            parameters = self.parameters.to_dict()

        proposed_by_kind = self.proposed_by_kind

        source_refs: list[dict[str, Any]] | Unset = UNSET
        if not isinstance(self.source_refs, Unset):
            source_refs = []
            for source_refs_item_data in self.source_refs:
                source_refs_item = source_refs_item_data.to_dict()
                source_refs.append(source_refs_item)

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "operation_type_id": operation_type_id,
                "target_entity_id": target_entity_id,
            }
        )
        if connector_id is not UNSET:
            field_dict["connector_id"] = connector_id
        if execute is not UNSET:
            field_dict["execute"] = execute
        if parameters is not UNSET:
            field_dict["parameters"] = parameters
        if proposed_by_kind is not UNSET:
            field_dict["proposed_by_kind"] = proposed_by_kind
        if source_refs is not UNSET:
            field_dict["source_refs"] = source_refs

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.operation_run_create_parameters import OperationRunCreateParameters  # noqa: PLC0415
        from ..models.operation_run_create_source_refs_item import OperationRunCreateSourceRefsItem  # noqa: PLC0415

        d = dict(src_dict)
        operation_type_id = UUID(d.pop("operation_type_id"))

        target_entity_id = UUID(d.pop("target_entity_id"))

        def _parse_connector_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                connector_id_type_0 = UUID(data)

                return connector_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        connector_id = _parse_connector_id(d.pop("connector_id", UNSET))

        execute = d.pop("execute", UNSET)

        _parameters = d.pop("parameters", UNSET)
        parameters: OperationRunCreateParameters | Unset
        if isinstance(_parameters, Unset):
            parameters = UNSET
        else:
            parameters = OperationRunCreateParameters.from_dict(_parameters)

        proposed_by_kind = d.pop("proposed_by_kind", UNSET)

        _source_refs = d.pop("source_refs", UNSET)
        source_refs: list[OperationRunCreateSourceRefsItem] | Unset = UNSET
        if _source_refs is not UNSET:
            source_refs = []
            for source_refs_item_data in _source_refs:
                source_refs_item = OperationRunCreateSourceRefsItem.from_dict(source_refs_item_data)

                source_refs.append(source_refs_item)

        operation_run_create = cls(
            operation_type_id=operation_type_id,
            target_entity_id=target_entity_id,
            connector_id=connector_id,
            execute=execute,
            parameters=parameters,
            proposed_by_kind=proposed_by_kind,
            source_refs=source_refs,
        )

        operation_run_create.additional_properties = d
        return operation_run_create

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
