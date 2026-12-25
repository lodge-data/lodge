from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.access_change_leftover import AccessChangeLeftover
    from ..models.access_change_operation import AccessChangeOperation


T = TypeVar("T", bound="AccessChangeResult")


@_attrs_define
class AccessChangeResult:
    """What approving the change did.

    Attributes:
        changed_rule_ids (list[str] | None | Unset):
        cleanup_left (list[AccessChangeLeftover] | None | Unset):
        deferred (list[AccessChangeOperation] | None | Unset):
        input_approvals (list[str] | None | Unset):
    """

    changed_rule_ids: list[str] | None | Unset = UNSET
    cleanup_left: list[AccessChangeLeftover] | None | Unset = UNSET
    deferred: list[AccessChangeOperation] | None | Unset = UNSET
    input_approvals: list[str] | None | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        changed_rule_ids: list[str] | None | Unset
        if isinstance(self.changed_rule_ids, Unset):
            changed_rule_ids = UNSET
        elif isinstance(self.changed_rule_ids, list):
            changed_rule_ids = self.changed_rule_ids

        else:
            changed_rule_ids = self.changed_rule_ids

        cleanup_left: list[dict[str, Any]] | None | Unset
        if isinstance(self.cleanup_left, Unset):
            cleanup_left = UNSET
        elif isinstance(self.cleanup_left, list):
            cleanup_left = []
            for cleanup_left_type_0_item_data in self.cleanup_left:
                cleanup_left_type_0_item = cleanup_left_type_0_item_data.to_dict()
                cleanup_left.append(cleanup_left_type_0_item)

        else:
            cleanup_left = self.cleanup_left

        deferred: list[dict[str, Any]] | None | Unset
        if isinstance(self.deferred, Unset):
            deferred = UNSET
        elif isinstance(self.deferred, list):
            deferred = []
            for deferred_type_0_item_data in self.deferred:
                deferred_type_0_item = deferred_type_0_item_data.to_dict()
                deferred.append(deferred_type_0_item)

        else:
            deferred = self.deferred

        input_approvals: list[str] | None | Unset
        if isinstance(self.input_approvals, Unset):
            input_approvals = UNSET
        elif isinstance(self.input_approvals, list):
            input_approvals = self.input_approvals

        else:
            input_approvals = self.input_approvals

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update({})
        if changed_rule_ids is not UNSET:
            field_dict["changed_rule_ids"] = changed_rule_ids
        if cleanup_left is not UNSET:
            field_dict["cleanup_left"] = cleanup_left
        if deferred is not UNSET:
            field_dict["deferred"] = deferred
        if input_approvals is not UNSET:
            field_dict["input_approvals"] = input_approvals

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.access_change_leftover import AccessChangeLeftover  # noqa: PLC0415
        from ..models.access_change_operation import AccessChangeOperation  # noqa: PLC0415

        d = dict(src_dict)

        def _parse_changed_rule_ids(data: object) -> list[str] | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, list):
                    raise TypeError()
                changed_rule_ids_type_0 = cast(list[str], data)

                return changed_rule_ids_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[str] | None | Unset, data)

        changed_rule_ids = _parse_changed_rule_ids(d.pop("changed_rule_ids", UNSET))

        def _parse_cleanup_left(data: object) -> list[AccessChangeLeftover] | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, list):
                    raise TypeError()
                cleanup_left_type_0 = []
                _cleanup_left_type_0 = data
                for cleanup_left_type_0_item_data in _cleanup_left_type_0:
                    cleanup_left_type_0_item = AccessChangeLeftover.from_dict(cleanup_left_type_0_item_data)

                    cleanup_left_type_0.append(cleanup_left_type_0_item)

                return cleanup_left_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[AccessChangeLeftover] | None | Unset, data)

        cleanup_left = _parse_cleanup_left(d.pop("cleanup_left", UNSET))

        def _parse_deferred(data: object) -> list[AccessChangeOperation] | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, list):
                    raise TypeError()
                deferred_type_0 = []
                _deferred_type_0 = data
                for deferred_type_0_item_data in _deferred_type_0:
                    deferred_type_0_item = AccessChangeOperation.from_dict(deferred_type_0_item_data)

                    deferred_type_0.append(deferred_type_0_item)

                return deferred_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[AccessChangeOperation] | None | Unset, data)

        deferred = _parse_deferred(d.pop("deferred", UNSET))

        def _parse_input_approvals(data: object) -> list[str] | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, list):
                    raise TypeError()
                input_approvals_type_0 = cast(list[str], data)

                return input_approvals_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[str] | None | Unset, data)

        input_approvals = _parse_input_approvals(d.pop("input_approvals", UNSET))

        access_change_result = cls(
            changed_rule_ids=changed_rule_ids,
            cleanup_left=cleanup_left,
            deferred=deferred,
            input_approvals=input_approvals,
        )

        access_change_result.additional_properties = d
        return access_change_result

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
