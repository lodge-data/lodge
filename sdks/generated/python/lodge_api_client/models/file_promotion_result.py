from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.file_promoted_asset_read import FilePromotedAssetRead


T = TypeVar("T", bound="FilePromotionResult")


@_attrs_define
class FilePromotionResult:
    """Response for promoting a File into semantic assets.

    Attributes:
        assets (list[FilePromotedAssetRead]):
        status (str):
        target_kind (str):
        indexing_blocked (None | str | Unset):
        job_id (None | Unset | UUID):
    """

    assets: list[FilePromotedAssetRead]
    status: str
    target_kind: str
    indexing_blocked: None | str | Unset = UNSET
    job_id: None | Unset | UUID = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        assets = []
        for assets_item_data in self.assets:
            assets_item = assets_item_data.to_dict()
            assets.append(assets_item)

        status = self.status

        target_kind = self.target_kind

        indexing_blocked: None | str | Unset
        if isinstance(self.indexing_blocked, Unset):
            indexing_blocked = UNSET
        else:
            indexing_blocked = self.indexing_blocked

        job_id: None | str | Unset
        if isinstance(self.job_id, Unset):
            job_id = UNSET
        elif isinstance(self.job_id, UUID):
            job_id = str(self.job_id)
        else:
            job_id = self.job_id

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "assets": assets,
                "status": status,
                "target_kind": target_kind,
            }
        )
        if indexing_blocked is not UNSET:
            field_dict["indexing_blocked"] = indexing_blocked
        if job_id is not UNSET:
            field_dict["job_id"] = job_id

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.file_promoted_asset_read import FilePromotedAssetRead  # noqa: PLC0415

        d = dict(src_dict)
        assets = []
        _assets = d.pop("assets")
        for assets_item_data in _assets:
            assets_item = FilePromotedAssetRead.from_dict(assets_item_data)

            assets.append(assets_item)

        status = d.pop("status")

        target_kind = d.pop("target_kind")

        def _parse_indexing_blocked(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        indexing_blocked = _parse_indexing_blocked(d.pop("indexing_blocked", UNSET))

        def _parse_job_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                job_id_type_0 = UUID(data)

                return job_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        job_id = _parse_job_id(d.pop("job_id", UNSET))

        file_promotion_result = cls(
            assets=assets,
            status=status,
            target_kind=target_kind,
            indexing_blocked=indexing_blocked,
            job_id=job_id,
        )

        file_promotion_result.additional_properties = d
        return file_promotion_result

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
