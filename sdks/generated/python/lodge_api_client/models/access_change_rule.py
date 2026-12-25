from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.access_rule_outline import AccessRuleOutline


T = TypeVar("T", bound="AccessChangeRule")


@_attrs_define
class AccessChangeRule:
    """A rule the change creates, changes or deletes.

    Attributes:
        change (str): created, changed, deleted, inputs_approved or inputs_withdrawn.
        description (str):
        enabled (bool):
        id (str):
        name (str):
        outline (AccessRuleOutline | None | Unset):
        people_given_access (int | None | Unset): Granting rules: how many people it gives keys to.
        records_closed (int | None | Unset): Restricting rules: how many of those nobody can open.
        records_matched (int | None | Unset): Restricting rules: how many records the rule covers.
    """

    change: str
    description: str
    enabled: bool
    id: str
    name: str
    outline: AccessRuleOutline | None | Unset = UNSET
    people_given_access: int | None | Unset = UNSET
    records_closed: int | None | Unset = UNSET
    records_matched: int | None | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.access_rule_outline import AccessRuleOutline  # noqa: PLC0415

        change = self.change

        description = self.description

        enabled = self.enabled

        id = self.id

        name = self.name

        outline: dict[str, Any] | None | Unset
        if isinstance(self.outline, Unset):
            outline = UNSET
        elif isinstance(self.outline, AccessRuleOutline):
            outline = self.outline.to_dict()
        else:
            outline = self.outline

        people_given_access: int | None | Unset
        if isinstance(self.people_given_access, Unset):
            people_given_access = UNSET
        else:
            people_given_access = self.people_given_access

        records_closed: int | None | Unset
        if isinstance(self.records_closed, Unset):
            records_closed = UNSET
        else:
            records_closed = self.records_closed

        records_matched: int | None | Unset
        if isinstance(self.records_matched, Unset):
            records_matched = UNSET
        else:
            records_matched = self.records_matched

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "change": change,
                "description": description,
                "enabled": enabled,
                "id": id,
                "name": name,
            }
        )
        if outline is not UNSET:
            field_dict["outline"] = outline
        if people_given_access is not UNSET:
            field_dict["people_given_access"] = people_given_access
        if records_closed is not UNSET:
            field_dict["records_closed"] = records_closed
        if records_matched is not UNSET:
            field_dict["records_matched"] = records_matched

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.access_rule_outline import AccessRuleOutline  # noqa: PLC0415

        d = dict(src_dict)
        change = d.pop("change")

        description = d.pop("description")

        enabled = d.pop("enabled")

        id = d.pop("id")

        name = d.pop("name")

        def _parse_outline(data: object) -> AccessRuleOutline | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                outline_type_0 = AccessRuleOutline.from_dict(data)

                return outline_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(AccessRuleOutline | None | Unset, data)

        outline = _parse_outline(d.pop("outline", UNSET))

        def _parse_people_given_access(data: object) -> int | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(int | None | Unset, data)

        people_given_access = _parse_people_given_access(d.pop("people_given_access", UNSET))

        def _parse_records_closed(data: object) -> int | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(int | None | Unset, data)

        records_closed = _parse_records_closed(d.pop("records_closed", UNSET))

        def _parse_records_matched(data: object) -> int | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(int | None | Unset, data)

        records_matched = _parse_records_matched(d.pop("records_matched", UNSET))

        access_change_rule = cls(
            change=change,
            description=description,
            enabled=enabled,
            id=id,
            name=name,
            outline=outline,
            people_given_access=people_given_access,
            records_closed=records_closed,
            records_matched=records_matched,
        )

        access_change_rule.additional_properties = d
        return access_change_rule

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
