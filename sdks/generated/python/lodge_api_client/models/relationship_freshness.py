from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

T = TypeVar("T", bound="RelationshipFreshness")


@_attrs_define
class RelationshipFreshness:
    """
    Attributes:
        status (str): "fresh", "stale", or "unbacked".
        active_evidence_count (int | Unset):  Default: 0.
        last_updated_at (None | str | Unset):
        source_kind (None | str | Unset):
        stale_evidence_count (int | Unset):  Default: 0.
    """

    status: str
    active_evidence_count: int | Unset = 0
    last_updated_at: None | str | Unset = UNSET
    source_kind: None | str | Unset = UNSET
    stale_evidence_count: int | Unset = 0
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        status = self.status

        active_evidence_count = self.active_evidence_count

        last_updated_at: None | str | Unset
        if isinstance(self.last_updated_at, Unset):
            last_updated_at = UNSET
        else:
            last_updated_at = self.last_updated_at

        source_kind: None | str | Unset
        if isinstance(self.source_kind, Unset):
            source_kind = UNSET
        else:
            source_kind = self.source_kind

        stale_evidence_count = self.stale_evidence_count

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "status": status,
            }
        )
        if active_evidence_count is not UNSET:
            field_dict["active_evidence_count"] = active_evidence_count
        if last_updated_at is not UNSET:
            field_dict["last_updated_at"] = last_updated_at
        if source_kind is not UNSET:
            field_dict["source_kind"] = source_kind
        if stale_evidence_count is not UNSET:
            field_dict["stale_evidence_count"] = stale_evidence_count

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        status = d.pop("status")

        active_evidence_count = d.pop("active_evidence_count", UNSET)

        def _parse_last_updated_at(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        last_updated_at = _parse_last_updated_at(d.pop("last_updated_at", UNSET))

        def _parse_source_kind(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        source_kind = _parse_source_kind(d.pop("source_kind", UNSET))

        stale_evidence_count = d.pop("stale_evidence_count", UNSET)

        relationship_freshness = cls(
            status=status,
            active_evidence_count=active_evidence_count,
            last_updated_at=last_updated_at,
            source_kind=source_kind,
            stale_evidence_count=stale_evidence_count,
        )

        relationship_freshness.additional_properties = d
        return relationship_freshness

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
