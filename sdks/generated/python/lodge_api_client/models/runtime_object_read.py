from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.runtime_object_read_state_visibility import RuntimeObjectReadStateVisibility
from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.runtime_object_read_properties import RuntimeObjectReadProperties
    from ..models.runtime_object_read_state_context import RuntimeObjectReadStateContext
    from ..models.runtime_operation_run_read import RuntimeOperationRunRead
    from ..models.runtime_related_entity_read import RuntimeRelatedEntityRead


T = TypeVar("T", bound="RuntimeObjectRead")


@_attrs_define
class RuntimeObjectRead:
    """
    Attributes:
        canonical_name (None | str):
        created_at (datetime.datetime):
        entity_type (str):
        entity_type_display_name (str):
        id (UUID):
        state (None | str):
        state_display_name (str):
        updated_at (datetime.datetime):
        latest_operation (None | RuntimeOperationRunRead | Unset):
        open_operation_count (int | Unset):  Default: 0.
        pending_approval_count (int | Unset):  Default: 0.
        properties (RuntimeObjectReadProperties | Unset):
        related_entities (list[RuntimeRelatedEntityRead] | Unset):
        related_entities_truncated (bool | Unset):  Default: False.
        related_entity_count (int | Unset):  Default: 0.
        state_context (RuntimeObjectReadStateContext | Unset):
        state_visibility (RuntimeObjectReadStateVisibility | Unset):  Default:
            RuntimeObjectReadStateVisibility.ACCESSIBLE.
    """

    canonical_name: None | str
    created_at: datetime.datetime
    entity_type: str
    entity_type_display_name: str
    id: UUID
    state: None | str
    state_display_name: str
    updated_at: datetime.datetime
    latest_operation: None | RuntimeOperationRunRead | Unset = UNSET
    open_operation_count: int | Unset = 0
    pending_approval_count: int | Unset = 0
    properties: RuntimeObjectReadProperties | Unset = UNSET
    related_entities: list[RuntimeRelatedEntityRead] | Unset = UNSET
    related_entities_truncated: bool | Unset = False
    related_entity_count: int | Unset = 0
    state_context: RuntimeObjectReadStateContext | Unset = UNSET
    state_visibility: RuntimeObjectReadStateVisibility | Unset = RuntimeObjectReadStateVisibility.ACCESSIBLE
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.runtime_operation_run_read import RuntimeOperationRunRead  # noqa: PLC0415

        canonical_name: None | str
        canonical_name = self.canonical_name

        created_at = self.created_at.isoformat()

        entity_type = self.entity_type

        entity_type_display_name = self.entity_type_display_name

        id = str(self.id)

        state: None | str
        state = self.state

        state_display_name = self.state_display_name

        updated_at = self.updated_at.isoformat()

        latest_operation: dict[str, Any] | None | Unset
        if isinstance(self.latest_operation, Unset):
            latest_operation = UNSET
        elif isinstance(self.latest_operation, RuntimeOperationRunRead):
            latest_operation = self.latest_operation.to_dict()
        else:
            latest_operation = self.latest_operation

        open_operation_count = self.open_operation_count

        pending_approval_count = self.pending_approval_count

        properties: dict[str, Any] | Unset = UNSET
        if not isinstance(self.properties, Unset):
            properties = self.properties.to_dict()

        related_entities: list[dict[str, Any]] | Unset = UNSET
        if not isinstance(self.related_entities, Unset):
            related_entities = []
            for related_entities_item_data in self.related_entities:
                related_entities_item = related_entities_item_data.to_dict()
                related_entities.append(related_entities_item)

        related_entities_truncated = self.related_entities_truncated

        related_entity_count = self.related_entity_count

        state_context: dict[str, Any] | Unset = UNSET
        if not isinstance(self.state_context, Unset):
            state_context = self.state_context.to_dict()

        state_visibility: str | Unset = UNSET
        if not isinstance(self.state_visibility, Unset):
            state_visibility = self.state_visibility.value

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "canonical_name": canonical_name,
                "created_at": created_at,
                "entity_type": entity_type,
                "entity_type_display_name": entity_type_display_name,
                "id": id,
                "state": state,
                "state_display_name": state_display_name,
                "updated_at": updated_at,
            }
        )
        if latest_operation is not UNSET:
            field_dict["latest_operation"] = latest_operation
        if open_operation_count is not UNSET:
            field_dict["open_operation_count"] = open_operation_count
        if pending_approval_count is not UNSET:
            field_dict["pending_approval_count"] = pending_approval_count
        if properties is not UNSET:
            field_dict["properties"] = properties
        if related_entities is not UNSET:
            field_dict["related_entities"] = related_entities
        if related_entities_truncated is not UNSET:
            field_dict["related_entities_truncated"] = related_entities_truncated
        if related_entity_count is not UNSET:
            field_dict["related_entity_count"] = related_entity_count
        if state_context is not UNSET:
            field_dict["state_context"] = state_context
        if state_visibility is not UNSET:
            field_dict["state_visibility"] = state_visibility

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.runtime_object_read_properties import RuntimeObjectReadProperties  # noqa: PLC0415
        from ..models.runtime_object_read_state_context import RuntimeObjectReadStateContext  # noqa: PLC0415
        from ..models.runtime_operation_run_read import RuntimeOperationRunRead  # noqa: PLC0415
        from ..models.runtime_related_entity_read import RuntimeRelatedEntityRead  # noqa: PLC0415

        d = dict(src_dict)

        def _parse_canonical_name(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        canonical_name = _parse_canonical_name(d.pop("canonical_name"))

        created_at = datetime.datetime.fromisoformat(d.pop("created_at"))

        entity_type = d.pop("entity_type")

        entity_type_display_name = d.pop("entity_type_display_name")

        id = UUID(d.pop("id"))

        def _parse_state(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        state = _parse_state(d.pop("state"))

        state_display_name = d.pop("state_display_name")

        updated_at = datetime.datetime.fromisoformat(d.pop("updated_at"))

        def _parse_latest_operation(data: object) -> None | RuntimeOperationRunRead | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                latest_operation_type_0 = RuntimeOperationRunRead.from_dict(data)

                return latest_operation_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | RuntimeOperationRunRead | Unset, data)

        latest_operation = _parse_latest_operation(d.pop("latest_operation", UNSET))

        open_operation_count = d.pop("open_operation_count", UNSET)

        pending_approval_count = d.pop("pending_approval_count", UNSET)

        _properties = d.pop("properties", UNSET)
        properties: RuntimeObjectReadProperties | Unset
        if isinstance(_properties, Unset):
            properties = UNSET
        else:
            properties = RuntimeObjectReadProperties.from_dict(_properties)

        _related_entities = d.pop("related_entities", UNSET)
        related_entities: list[RuntimeRelatedEntityRead] | Unset = UNSET
        if _related_entities is not UNSET:
            related_entities = []
            for related_entities_item_data in _related_entities:
                related_entities_item = RuntimeRelatedEntityRead.from_dict(related_entities_item_data)

                related_entities.append(related_entities_item)

        related_entities_truncated = d.pop("related_entities_truncated", UNSET)

        related_entity_count = d.pop("related_entity_count", UNSET)

        _state_context = d.pop("state_context", UNSET)
        state_context: RuntimeObjectReadStateContext | Unset
        if isinstance(_state_context, Unset):
            state_context = UNSET
        else:
            state_context = RuntimeObjectReadStateContext.from_dict(_state_context)

        _state_visibility = d.pop("state_visibility", UNSET)
        state_visibility: RuntimeObjectReadStateVisibility | Unset
        if isinstance(_state_visibility, Unset):
            state_visibility = UNSET
        else:
            state_visibility = RuntimeObjectReadStateVisibility(_state_visibility)

        runtime_object_read = cls(
            canonical_name=canonical_name,
            created_at=created_at,
            entity_type=entity_type,
            entity_type_display_name=entity_type_display_name,
            id=id,
            state=state,
            state_display_name=state_display_name,
            updated_at=updated_at,
            latest_operation=latest_operation,
            open_operation_count=open_operation_count,
            pending_approval_count=pending_approval_count,
            properties=properties,
            related_entities=related_entities,
            related_entities_truncated=related_entities_truncated,
            related_entity_count=related_entity_count,
            state_context=state_context,
            state_visibility=state_visibility,
        )

        runtime_object_read.additional_properties = d
        return runtime_object_read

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
