from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.profile_claim_group_source_counts_type_0 import ProfileClaimGroupSourceCountsType0


T = TypeVar("T", bound="ProfileClaimGroup")


@_attrs_define
class ProfileClaimGroup:
    """Evidence collected for one property, with its current value.

    Attributes:
        confidence (float | None | Unset):
        current_value (Any | Unset): Readable current value.
        evidence_count (int | None | Unset):
        has_conflict (bool | None | Unset):
        latest_recorded_at (None | str | Unset):
        property_name (None | str | Unset):
        source_counts (None | ProfileClaimGroupSourceCountsType0 | Unset):
        source_kinds (list[str] | None | Unset):
        statuses (list[str] | None | Unset):
        value_fingerprint_count (int | None | Unset):
        value_fingerprints (list[str] | None | Unset):
        value_fingerprints_complete (bool | None | Unset):
    """

    confidence: float | None | Unset = UNSET
    current_value: Any | Unset = UNSET
    evidence_count: int | None | Unset = UNSET
    has_conflict: bool | None | Unset = UNSET
    latest_recorded_at: None | str | Unset = UNSET
    property_name: None | str | Unset = UNSET
    source_counts: None | ProfileClaimGroupSourceCountsType0 | Unset = UNSET
    source_kinds: list[str] | None | Unset = UNSET
    statuses: list[str] | None | Unset = UNSET
    value_fingerprint_count: int | None | Unset = UNSET
    value_fingerprints: list[str] | None | Unset = UNSET
    value_fingerprints_complete: bool | None | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.profile_claim_group_source_counts_type_0 import ProfileClaimGroupSourceCountsType0  # noqa: PLC0415

        confidence: float | None | Unset
        if isinstance(self.confidence, Unset):
            confidence = UNSET
        else:
            confidence = self.confidence

        current_value = self.current_value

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

        source_counts: dict[str, Any] | None | Unset
        if isinstance(self.source_counts, Unset):
            source_counts = UNSET
        elif isinstance(self.source_counts, ProfileClaimGroupSourceCountsType0):
            source_counts = self.source_counts.to_dict()
        else:
            source_counts = self.source_counts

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

        value_fingerprint_count: int | None | Unset
        if isinstance(self.value_fingerprint_count, Unset):
            value_fingerprint_count = UNSET
        else:
            value_fingerprint_count = self.value_fingerprint_count

        value_fingerprints: list[str] | None | Unset
        if isinstance(self.value_fingerprints, Unset):
            value_fingerprints = UNSET
        elif isinstance(self.value_fingerprints, list):
            value_fingerprints = self.value_fingerprints

        else:
            value_fingerprints = self.value_fingerprints

        value_fingerprints_complete: bool | None | Unset
        if isinstance(self.value_fingerprints_complete, Unset):
            value_fingerprints_complete = UNSET
        else:
            value_fingerprints_complete = self.value_fingerprints_complete

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update({})
        if confidence is not UNSET:
            field_dict["confidence"] = confidence
        if current_value is not UNSET:
            field_dict["current_value"] = current_value
        if evidence_count is not UNSET:
            field_dict["evidence_count"] = evidence_count
        if has_conflict is not UNSET:
            field_dict["has_conflict"] = has_conflict
        if latest_recorded_at is not UNSET:
            field_dict["latest_recorded_at"] = latest_recorded_at
        if property_name is not UNSET:
            field_dict["property_name"] = property_name
        if source_counts is not UNSET:
            field_dict["source_counts"] = source_counts
        if source_kinds is not UNSET:
            field_dict["source_kinds"] = source_kinds
        if statuses is not UNSET:
            field_dict["statuses"] = statuses
        if value_fingerprint_count is not UNSET:
            field_dict["value_fingerprint_count"] = value_fingerprint_count
        if value_fingerprints is not UNSET:
            field_dict["value_fingerprints"] = value_fingerprints
        if value_fingerprints_complete is not UNSET:
            field_dict["value_fingerprints_complete"] = value_fingerprints_complete

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.profile_claim_group_source_counts_type_0 import ProfileClaimGroupSourceCountsType0  # noqa: PLC0415

        d = dict(src_dict)

        def _parse_confidence(data: object) -> float | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(float | None | Unset, data)

        confidence = _parse_confidence(d.pop("confidence", UNSET))

        current_value = d.pop("current_value", UNSET)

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

        def _parse_source_counts(data: object) -> None | ProfileClaimGroupSourceCountsType0 | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                source_counts_type_0 = ProfileClaimGroupSourceCountsType0.from_dict(data)

                return source_counts_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | ProfileClaimGroupSourceCountsType0 | Unset, data)

        source_counts = _parse_source_counts(d.pop("source_counts", UNSET))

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

        def _parse_value_fingerprint_count(data: object) -> int | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(int | None | Unset, data)

        value_fingerprint_count = _parse_value_fingerprint_count(d.pop("value_fingerprint_count", UNSET))

        def _parse_value_fingerprints(data: object) -> list[str] | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, list):
                    raise TypeError()
                value_fingerprints_type_0 = cast(list[str], data)

                return value_fingerprints_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[str] | None | Unset, data)

        value_fingerprints = _parse_value_fingerprints(d.pop("value_fingerprints", UNSET))

        def _parse_value_fingerprints_complete(data: object) -> bool | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(bool | None | Unset, data)

        value_fingerprints_complete = _parse_value_fingerprints_complete(d.pop("value_fingerprints_complete", UNSET))

        profile_claim_group = cls(
            confidence=confidence,
            current_value=current_value,
            evidence_count=evidence_count,
            has_conflict=has_conflict,
            latest_recorded_at=latest_recorded_at,
            property_name=property_name,
            source_counts=source_counts,
            source_kinds=source_kinds,
            statuses=statuses,
            value_fingerprint_count=value_fingerprint_count,
            value_fingerprints=value_fingerprints,
            value_fingerprints_complete=value_fingerprints_complete,
        )

        profile_claim_group.additional_properties = d
        return profile_claim_group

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
