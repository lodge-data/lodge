from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.relationship_evidence_source_locator_type_0 import RelationshipEvidenceSourceLocatorType0


T = TypeVar("T", bound="RelationshipEvidenceSource")


@_attrs_define
class RelationshipEvidenceSource:
    """
    Attributes:
        asset_id (None | Unset | UUID):
        asset_kind (None | str | Unset):
        locator (None | RelationshipEvidenceSourceLocatorType0 | Unset):
        materialization_id (None | Unset | UUID):
    """

    asset_id: None | Unset | UUID = UNSET
    asset_kind: None | str | Unset = UNSET
    locator: None | RelationshipEvidenceSourceLocatorType0 | Unset = UNSET
    materialization_id: None | Unset | UUID = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.relationship_evidence_source_locator_type_0 import RelationshipEvidenceSourceLocatorType0  # noqa: PLC0415

        asset_id: None | str | Unset
        if isinstance(self.asset_id, Unset):
            asset_id = UNSET
        elif isinstance(self.asset_id, UUID):
            asset_id = str(self.asset_id)
        else:
            asset_id = self.asset_id

        asset_kind: None | str | Unset
        if isinstance(self.asset_kind, Unset):
            asset_kind = UNSET
        else:
            asset_kind = self.asset_kind

        locator: dict[str, Any] | None | Unset
        if isinstance(self.locator, Unset):
            locator = UNSET
        elif isinstance(self.locator, RelationshipEvidenceSourceLocatorType0):
            locator = self.locator.to_dict()
        else:
            locator = self.locator

        materialization_id: None | str | Unset
        if isinstance(self.materialization_id, Unset):
            materialization_id = UNSET
        elif isinstance(self.materialization_id, UUID):
            materialization_id = str(self.materialization_id)
        else:
            materialization_id = self.materialization_id

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update({})
        if asset_id is not UNSET:
            field_dict["asset_id"] = asset_id
        if asset_kind is not UNSET:
            field_dict["asset_kind"] = asset_kind
        if locator is not UNSET:
            field_dict["locator"] = locator
        if materialization_id is not UNSET:
            field_dict["materialization_id"] = materialization_id

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.relationship_evidence_source_locator_type_0 import RelationshipEvidenceSourceLocatorType0  # noqa: PLC0415

        d = dict(src_dict)

        def _parse_asset_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                asset_id_type_0 = UUID(data)

                return asset_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        asset_id = _parse_asset_id(d.pop("asset_id", UNSET))

        def _parse_asset_kind(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        asset_kind = _parse_asset_kind(d.pop("asset_kind", UNSET))

        def _parse_locator(data: object) -> None | RelationshipEvidenceSourceLocatorType0 | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                locator_type_0 = RelationshipEvidenceSourceLocatorType0.from_dict(data)

                return locator_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | RelationshipEvidenceSourceLocatorType0 | Unset, data)

        locator = _parse_locator(d.pop("locator", UNSET))

        def _parse_materialization_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                materialization_id_type_0 = UUID(data)

                return materialization_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        materialization_id = _parse_materialization_id(d.pop("materialization_id", UNSET))

        relationship_evidence_source = cls(
            asset_id=asset_id,
            asset_kind=asset_kind,
            locator=locator,
            materialization_id=materialization_id,
        )

        relationship_evidence_source.additional_properties = d
        return relationship_evidence_source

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
