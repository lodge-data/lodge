from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.identifier_resolve_item_reason_type_0 import IdentifierResolveItemReasonType0
from ..models.identifier_resolve_item_status import IdentifierResolveItemStatus
from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.identifier_match import IdentifierMatch


T = TypeVar("T", bound="IdentifierResolveItem")


@_attrs_define
class IdentifierResolveItem:
    """
    Attributes:
        matches (list[IdentifierMatch]):
        normalized_value (None | str): The stored form it was looked up as; null when the namespace rejects it.
        status (IdentifierResolveItemStatus): `resolved`: one entity. `ambiguous`: several entities answer to the value;
            all are in `matches`. `unresolved`: nothing visible answers to it.
        value (str): The value exactly as submitted.
        reason (IdentifierResolveItemReasonType0 | None | Unset): Why a value is unresolved. A value whose only answers
            are hidden from the caller is `no_live_match`, exactly as one nobody claimed.
    """

    matches: list[IdentifierMatch]
    normalized_value: None | str
    status: IdentifierResolveItemStatus
    value: str
    reason: IdentifierResolveItemReasonType0 | None | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        matches = []
        for matches_item_data in self.matches:
            matches_item = matches_item_data.to_dict()
            matches.append(matches_item)

        normalized_value: None | str
        normalized_value = self.normalized_value

        status = self.status.value

        value = self.value

        reason: None | str | Unset
        if isinstance(self.reason, Unset):
            reason = UNSET
        elif isinstance(self.reason, IdentifierResolveItemReasonType0):
            reason = self.reason.value
        else:
            reason = self.reason

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "matches": matches,
                "normalized_value": normalized_value,
                "status": status,
                "value": value,
            }
        )
        if reason is not UNSET:
            field_dict["reason"] = reason

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.identifier_match import IdentifierMatch  # noqa: PLC0415

        d = dict(src_dict)
        matches = []
        _matches = d.pop("matches")
        for matches_item_data in _matches:
            matches_item = IdentifierMatch.from_dict(matches_item_data)

            matches.append(matches_item)

        def _parse_normalized_value(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        normalized_value = _parse_normalized_value(d.pop("normalized_value"))

        status = IdentifierResolveItemStatus(d.pop("status"))

        value = d.pop("value")

        def _parse_reason(data: object) -> IdentifierResolveItemReasonType0 | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                reason_type_0 = IdentifierResolveItemReasonType0(data)

                return reason_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(IdentifierResolveItemReasonType0 | None | Unset, data)

        reason = _parse_reason(d.pop("reason", UNSET))

        identifier_resolve_item = cls(
            matches=matches,
            normalized_value=normalized_value,
            status=status,
            value=value,
            reason=reason,
        )

        identifier_resolve_item.additional_properties = d
        return identifier_resolve_item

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
