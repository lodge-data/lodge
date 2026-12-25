from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.profile_source_counts_source_kinds_type_0 import ProfileSourceCountsSourceKindsType0


T = TypeVar("T", bound="ProfileSourceCounts")


@_attrs_define
class ProfileSourceCounts:
    """
    Attributes:
        document_contributions (int | None | Unset):
        projection_runs (int | None | Unset):
        property_provenance (int | None | Unset):
        source_contributions (int | None | Unset):
        source_kinds (None | ProfileSourceCountsSourceKindsType0 | Unset):
        tabular_contributions (int | None | Unset):
    """

    document_contributions: int | None | Unset = UNSET
    projection_runs: int | None | Unset = UNSET
    property_provenance: int | None | Unset = UNSET
    source_contributions: int | None | Unset = UNSET
    source_kinds: None | ProfileSourceCountsSourceKindsType0 | Unset = UNSET
    tabular_contributions: int | None | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.profile_source_counts_source_kinds_type_0 import ProfileSourceCountsSourceKindsType0  # noqa: PLC0415

        document_contributions: int | None | Unset
        if isinstance(self.document_contributions, Unset):
            document_contributions = UNSET
        else:
            document_contributions = self.document_contributions

        projection_runs: int | None | Unset
        if isinstance(self.projection_runs, Unset):
            projection_runs = UNSET
        else:
            projection_runs = self.projection_runs

        property_provenance: int | None | Unset
        if isinstance(self.property_provenance, Unset):
            property_provenance = UNSET
        else:
            property_provenance = self.property_provenance

        source_contributions: int | None | Unset
        if isinstance(self.source_contributions, Unset):
            source_contributions = UNSET
        else:
            source_contributions = self.source_contributions

        source_kinds: dict[str, Any] | None | Unset
        if isinstance(self.source_kinds, Unset):
            source_kinds = UNSET
        elif isinstance(self.source_kinds, ProfileSourceCountsSourceKindsType0):
            source_kinds = self.source_kinds.to_dict()
        else:
            source_kinds = self.source_kinds

        tabular_contributions: int | None | Unset
        if isinstance(self.tabular_contributions, Unset):
            tabular_contributions = UNSET
        else:
            tabular_contributions = self.tabular_contributions

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update({})
        if document_contributions is not UNSET:
            field_dict["document_contributions"] = document_contributions
        if projection_runs is not UNSET:
            field_dict["projection_runs"] = projection_runs
        if property_provenance is not UNSET:
            field_dict["property_provenance"] = property_provenance
        if source_contributions is not UNSET:
            field_dict["source_contributions"] = source_contributions
        if source_kinds is not UNSET:
            field_dict["source_kinds"] = source_kinds
        if tabular_contributions is not UNSET:
            field_dict["tabular_contributions"] = tabular_contributions

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.profile_source_counts_source_kinds_type_0 import ProfileSourceCountsSourceKindsType0  # noqa: PLC0415

        d = dict(src_dict)

        def _parse_document_contributions(data: object) -> int | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(int | None | Unset, data)

        document_contributions = _parse_document_contributions(d.pop("document_contributions", UNSET))

        def _parse_projection_runs(data: object) -> int | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(int | None | Unset, data)

        projection_runs = _parse_projection_runs(d.pop("projection_runs", UNSET))

        def _parse_property_provenance(data: object) -> int | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(int | None | Unset, data)

        property_provenance = _parse_property_provenance(d.pop("property_provenance", UNSET))

        def _parse_source_contributions(data: object) -> int | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(int | None | Unset, data)

        source_contributions = _parse_source_contributions(d.pop("source_contributions", UNSET))

        def _parse_source_kinds(data: object) -> None | ProfileSourceCountsSourceKindsType0 | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                source_kinds_type_0 = ProfileSourceCountsSourceKindsType0.from_dict(data)

                return source_kinds_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | ProfileSourceCountsSourceKindsType0 | Unset, data)

        source_kinds = _parse_source_kinds(d.pop("source_kinds", UNSET))

        def _parse_tabular_contributions(data: object) -> int | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(int | None | Unset, data)

        tabular_contributions = _parse_tabular_contributions(d.pop("tabular_contributions", UNSET))

        profile_source_counts = cls(
            document_contributions=document_contributions,
            projection_runs=projection_runs,
            property_provenance=property_provenance,
            source_contributions=source_contributions,
            source_kinds=source_kinds,
            tabular_contributions=tabular_contributions,
        )

        profile_source_counts.additional_properties = d
        return profile_source_counts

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
