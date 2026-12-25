from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.access_input_approval_state import AccessInputApprovalState

if TYPE_CHECKING:
    from ..models.access_input_source import AccessInputSource


T = TypeVar("T", bound="AccessInputApproval")


@_attrs_define
class AccessInputApproval:
    """Whether a person approved what a data-reading rule reads.

    Attributes:
        approval_ids (list[UUID]):
        required (bool):
        sources (list[AccessInputSource]):
        state (AccessInputApprovalState):
    """

    approval_ids: list[UUID]
    required: bool
    sources: list[AccessInputSource]
    state: AccessInputApprovalState
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        approval_ids = []
        for approval_ids_item_data in self.approval_ids:
            approval_ids_item = str(approval_ids_item_data)
            approval_ids.append(approval_ids_item)

        required = self.required

        sources = []
        for sources_item_data in self.sources:
            sources_item = sources_item_data.to_dict()
            sources.append(sources_item)

        state = self.state.value

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "approval_ids": approval_ids,
                "required": required,
                "sources": sources,
                "state": state,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.access_input_source import AccessInputSource  # noqa: PLC0415

        d = dict(src_dict)
        approval_ids = []
        _approval_ids = d.pop("approval_ids")
        for approval_ids_item_data in _approval_ids:
            approval_ids_item = UUID(approval_ids_item_data)

            approval_ids.append(approval_ids_item)

        required = d.pop("required")

        sources = []
        _sources = d.pop("sources")
        for sources_item_data in _sources:
            sources_item = AccessInputSource.from_dict(sources_item_data)

            sources.append(sources_item)

        state = AccessInputApprovalState(d.pop("state"))

        access_input_approval = cls(
            approval_ids=approval_ids,
            required=required,
            sources=sources,
            state=state,
        )

        access_input_approval.additional_properties = d
        return access_input_approval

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
