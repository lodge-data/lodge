from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.profile_provenance_summary_property_summaries_type_0 import (
        ProfileProvenanceSummaryPropertySummariesType0,
    )


T = TypeVar("T", bound="ProfileProvenanceSummary")


@_attrs_define
class ProfileProvenanceSummary:
    """
    Attributes:
        claim_group_count (int | None | Unset):
        claim_group_total_count (int | None | Unset):
        claim_groups_complete (bool | None | Unset):
        conflict_count (int | None | Unset):
        evidence_count (int | None | Unset):
        properties_complete (bool | None | Unset):
        property_count (int | None | Unset):
        property_summaries (None | ProfileProvenanceSummaryPropertySummariesType0 | Unset):
        property_total_count (int | None | Unset):
    """

    claim_group_count: int | None | Unset = UNSET
    claim_group_total_count: int | None | Unset = UNSET
    claim_groups_complete: bool | None | Unset = UNSET
    conflict_count: int | None | Unset = UNSET
    evidence_count: int | None | Unset = UNSET
    properties_complete: bool | None | Unset = UNSET
    property_count: int | None | Unset = UNSET
    property_summaries: None | ProfileProvenanceSummaryPropertySummariesType0 | Unset = UNSET
    property_total_count: int | None | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.profile_provenance_summary_property_summaries_type_0 import (
            ProfileProvenanceSummaryPropertySummariesType0,  # noqa: PLC0415
        )

        claim_group_count: int | None | Unset
        if isinstance(self.claim_group_count, Unset):
            claim_group_count = UNSET
        else:
            claim_group_count = self.claim_group_count

        claim_group_total_count: int | None | Unset
        if isinstance(self.claim_group_total_count, Unset):
            claim_group_total_count = UNSET
        else:
            claim_group_total_count = self.claim_group_total_count

        claim_groups_complete: bool | None | Unset
        if isinstance(self.claim_groups_complete, Unset):
            claim_groups_complete = UNSET
        else:
            claim_groups_complete = self.claim_groups_complete

        conflict_count: int | None | Unset
        if isinstance(self.conflict_count, Unset):
            conflict_count = UNSET
        else:
            conflict_count = self.conflict_count

        evidence_count: int | None | Unset
        if isinstance(self.evidence_count, Unset):
            evidence_count = UNSET
        else:
            evidence_count = self.evidence_count

        properties_complete: bool | None | Unset
        if isinstance(self.properties_complete, Unset):
            properties_complete = UNSET
        else:
            properties_complete = self.properties_complete

        property_count: int | None | Unset
        if isinstance(self.property_count, Unset):
            property_count = UNSET
        else:
            property_count = self.property_count

        property_summaries: dict[str, Any] | None | Unset
        if isinstance(self.property_summaries, Unset):
            property_summaries = UNSET
        elif isinstance(self.property_summaries, ProfileProvenanceSummaryPropertySummariesType0):
            property_summaries = self.property_summaries.to_dict()
        else:
            property_summaries = self.property_summaries

        property_total_count: int | None | Unset
        if isinstance(self.property_total_count, Unset):
            property_total_count = UNSET
        else:
            property_total_count = self.property_total_count

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update({})
        if claim_group_count is not UNSET:
            field_dict["claim_group_count"] = claim_group_count
        if claim_group_total_count is not UNSET:
            field_dict["claim_group_total_count"] = claim_group_total_count
        if claim_groups_complete is not UNSET:
            field_dict["claim_groups_complete"] = claim_groups_complete
        if conflict_count is not UNSET:
            field_dict["conflict_count"] = conflict_count
        if evidence_count is not UNSET:
            field_dict["evidence_count"] = evidence_count
        if properties_complete is not UNSET:
            field_dict["properties_complete"] = properties_complete
        if property_count is not UNSET:
            field_dict["property_count"] = property_count
        if property_summaries is not UNSET:
            field_dict["property_summaries"] = property_summaries
        if property_total_count is not UNSET:
            field_dict["property_total_count"] = property_total_count

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.profile_provenance_summary_property_summaries_type_0 import (
            ProfileProvenanceSummaryPropertySummariesType0,  # noqa: PLC0415
        )

        d = dict(src_dict)

        def _parse_claim_group_count(data: object) -> int | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(int | None | Unset, data)

        claim_group_count = _parse_claim_group_count(d.pop("claim_group_count", UNSET))

        def _parse_claim_group_total_count(data: object) -> int | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(int | None | Unset, data)

        claim_group_total_count = _parse_claim_group_total_count(d.pop("claim_group_total_count", UNSET))

        def _parse_claim_groups_complete(data: object) -> bool | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(bool | None | Unset, data)

        claim_groups_complete = _parse_claim_groups_complete(d.pop("claim_groups_complete", UNSET))

        def _parse_conflict_count(data: object) -> int | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(int | None | Unset, data)

        conflict_count = _parse_conflict_count(d.pop("conflict_count", UNSET))

        def _parse_evidence_count(data: object) -> int | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(int | None | Unset, data)

        evidence_count = _parse_evidence_count(d.pop("evidence_count", UNSET))

        def _parse_properties_complete(data: object) -> bool | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(bool | None | Unset, data)

        properties_complete = _parse_properties_complete(d.pop("properties_complete", UNSET))

        def _parse_property_count(data: object) -> int | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(int | None | Unset, data)

        property_count = _parse_property_count(d.pop("property_count", UNSET))

        def _parse_property_summaries(data: object) -> None | ProfileProvenanceSummaryPropertySummariesType0 | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                property_summaries_type_0 = ProfileProvenanceSummaryPropertySummariesType0.from_dict(data)

                return property_summaries_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | ProfileProvenanceSummaryPropertySummariesType0 | Unset, data)

        property_summaries = _parse_property_summaries(d.pop("property_summaries", UNSET))

        def _parse_property_total_count(data: object) -> int | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(int | None | Unset, data)

        property_total_count = _parse_property_total_count(d.pop("property_total_count", UNSET))

        profile_provenance_summary = cls(
            claim_group_count=claim_group_count,
            claim_group_total_count=claim_group_total_count,
            claim_groups_complete=claim_groups_complete,
            conflict_count=conflict_count,
            evidence_count=evidence_count,
            properties_complete=properties_complete,
            property_count=property_count,
            property_summaries=property_summaries,
            property_total_count=property_total_count,
        )

        profile_provenance_summary.additional_properties = d
        return profile_provenance_summary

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
