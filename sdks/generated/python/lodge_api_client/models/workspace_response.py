from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.asset_descriptor import AssetDescriptor
    from ..models.tag_facet import TagFacet
    from ..models.workspace_facet import WorkspaceFacet


T = TypeVar("T", bound="WorkspaceResponse")


@_attrs_define
class WorkspaceResponse:
    """Response payload for ``GET /projects/{project_id}/workspace``.

    Attributes:
        assets (list[AssetDescriptor]):
        facets (list[WorkspaceFacet]):
        limit (int):
        offset (int):
        project_id (UUID):
        tag_facets (list[TagFacet]):
        total (int):
        search_degraded (bool | Unset):  Default: False.
        search_warning (None | str | Unset):
        total_exact (bool | Unset):  Default: True.
    """

    assets: list[AssetDescriptor]
    facets: list[WorkspaceFacet]
    limit: int
    offset: int
    project_id: UUID
    tag_facets: list[TagFacet]
    total: int
    search_degraded: bool | Unset = False
    search_warning: None | str | Unset = UNSET
    total_exact: bool | Unset = True
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        assets = []
        for assets_item_data in self.assets:
            assets_item = assets_item_data.to_dict()
            assets.append(assets_item)

        facets = []
        for facets_item_data in self.facets:
            facets_item = facets_item_data.to_dict()
            facets.append(facets_item)

        limit = self.limit

        offset = self.offset

        project_id = str(self.project_id)

        tag_facets = []
        for tag_facets_item_data in self.tag_facets:
            tag_facets_item = tag_facets_item_data.to_dict()
            tag_facets.append(tag_facets_item)

        total = self.total

        search_degraded = self.search_degraded

        search_warning: None | str | Unset
        if isinstance(self.search_warning, Unset):
            search_warning = UNSET
        else:
            search_warning = self.search_warning

        total_exact = self.total_exact

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "assets": assets,
                "facets": facets,
                "limit": limit,
                "offset": offset,
                "project_id": project_id,
                "tag_facets": tag_facets,
                "total": total,
            }
        )
        if search_degraded is not UNSET:
            field_dict["search_degraded"] = search_degraded
        if search_warning is not UNSET:
            field_dict["search_warning"] = search_warning
        if total_exact is not UNSET:
            field_dict["total_exact"] = total_exact

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.asset_descriptor import AssetDescriptor  # noqa: PLC0415
        from ..models.tag_facet import TagFacet  # noqa: PLC0415
        from ..models.workspace_facet import WorkspaceFacet  # noqa: PLC0415

        d = dict(src_dict)
        assets = []
        _assets = d.pop("assets")
        for assets_item_data in _assets:
            assets_item = AssetDescriptor.from_dict(assets_item_data)

            assets.append(assets_item)

        facets = []
        _facets = d.pop("facets")
        for facets_item_data in _facets:
            facets_item = WorkspaceFacet.from_dict(facets_item_data)

            facets.append(facets_item)

        limit = d.pop("limit")

        offset = d.pop("offset")

        project_id = UUID(d.pop("project_id"))

        tag_facets = []
        _tag_facets = d.pop("tag_facets")
        for tag_facets_item_data in _tag_facets:
            tag_facets_item = TagFacet.from_dict(tag_facets_item_data)

            tag_facets.append(tag_facets_item)

        total = d.pop("total")

        search_degraded = d.pop("search_degraded", UNSET)

        def _parse_search_warning(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        search_warning = _parse_search_warning(d.pop("search_warning", UNSET))

        total_exact = d.pop("total_exact", UNSET)

        workspace_response = cls(
            assets=assets,
            facets=facets,
            limit=limit,
            offset=offset,
            project_id=project_id,
            tag_facets=tag_facets,
            total=total,
            search_degraded=search_degraded,
            search_warning=search_warning,
            total_exact=total_exact,
        )

        workspace_response.additional_properties = d
        return workspace_response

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
