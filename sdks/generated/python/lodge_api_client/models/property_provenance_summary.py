from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

T = TypeVar("T", bound="PropertyProvenanceSummary")


@_attrs_define
class PropertyProvenanceSummary:
    """
    Attributes:
        evidence_count (int | None | Unset):
        has_conflict (bool | None | Unset):
        latest_recorded_at (None | str | Unset):
        property_name (None | str | Unset):
        source_kinds (list[str] | None | Unset):
        statuses (list[str] | None | Unset):
    """

    evidence_count: int | None | Unset = UNSET
    has_conflict: bool | None | Unset = UNSET
    latest_recorded_at: None | str | Unset = UNSET
    property_name: None | str | Unset = UNSET
    source_kinds: list[str] | None | Unset = UNSET
    statuses: list[str] | None | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        evidence_count: int | None | Unset
        if isinstance(self.evidence_count, Unset):
            evidence_count = UNSET
        else:
            evidence_count = self.evidence_count

        has_conflict: bool | None | Unset
        if isinstance(self.has_conflict, Unset):
            has_conflict = UNSET
        else:
            has_conflict = self.has_conflict

        latest_recorded_at: None | str | Unset
        if isinstance(self.latest_recorded_at, Unset):
            latest_recorded_at = UNSET
        else:
            latest_recorded_at = self.latest_recorded_at

        property_name: None | str | Unset
        if isinstance(self.property_name, Unset):
            property_name = UNSET
        else:
            property_name = self.property_name

        source_kinds: list[str] | None | Unset
        if isinstance(self.source_kinds, Unset):
            source_kinds = UNSET
        elif isinstance(self.source_kinds, list):
            source_kinds = self.source_kinds

        else:
            source_kinds = self.source_kinds

        statuses: list[str] | None | Unset
        if isinstance(self.statuses, Unset):
            statuses = UNSET
        elif isinstance(self.statuses, list):
            statuses = self.statuses

        else:
            statuses = self.statuses

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update({})
        if evidence_count is not UNSET:
            field_dict["evidence_count"] = evidence_count
        if has_conflict is not UNSET:
            field_dict["has_conflict"] = has_conflict
        if latest_recorded_at is not UNSET:
            field_dict["latest_recorded_at"] = latest_recorded_at
        if property_name is not UNSET:
            field_dict["property_name"] = property_name
        if source_kinds is not UNSET:
            field_dict["source_kinds"] = source_kinds
        if statuses is not UNSET:
            field_dict["statuses"] = statuses

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)

        def _parse_evidence_count(data: object) -> int | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(int | None | Unset, data)

        evidence_count = _parse_evidence_count(d.pop("evidence_count", UNSET))

        def _parse_has_conflict(data: object) -> bool | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(bool | None | Unset, data)

        has_conflict = _parse_has_conflict(d.pop("has_conflict", UNSET))

        def _parse_latest_recorded_at(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        latest_recorded_at = _parse_latest_recorded_at(d.pop("latest_recorded_at", UNSET))

        def _parse_property_name(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        property_name = _parse_property_name(d.pop("property_name", UNSET))

        def _parse_source_kinds(data: object) -> list[str] | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, list):
                    raise TypeError()
                source_kinds_type_0 = cast(list[str], data)

                return source_kinds_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[str] | None | Unset, data)

        source_kinds = _parse_source_kinds(d.pop("source_kinds", UNSET))

        def _parse_statuses(data: object) -> list[str] | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, list):
                    raise TypeError()
                statuses_type_0 = cast(list[str], data)

                return statuses_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[str] | None | Unset, data)

        statuses = _parse_statuses(d.pop("statuses", UNSET))

        property_provenance_summary = cls(
            evidence_count=evidence_count,
            has_conflict=has_conflict,
            latest_recorded_at=latest_recorded_at,
            property_name=property_name,
            source_kinds=source_kinds,
            statuses=statuses,
        )

        property_provenance_summary.additional_properties = d
        return property_provenance_summary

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
