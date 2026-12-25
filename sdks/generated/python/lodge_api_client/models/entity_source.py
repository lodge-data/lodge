from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

if TYPE_CHECKING:
    from ..models.entity_source_locator_type_0 import EntitySourceLocatorType0


T = TypeVar("T", bound="EntitySource")


@_attrs_define
class EntitySource:
    """
    Attributes:
        asset_id (str):
        asset_kind (str):
        association (str): "extracted" or "attached".
        document_id (None | UUID): null for a non-document source link.
        locator (EntitySourceLocatorType0 | None):
        source_link_id (None | UUID):
        title (None | str):
        url (None | str):
    """

    asset_id: str
    asset_kind: str
    association: str
    document_id: None | UUID
    locator: EntitySourceLocatorType0 | None
    source_link_id: None | UUID
    title: None | str
    url: None | str
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.entity_source_locator_type_0 import EntitySourceLocatorType0  # noqa: PLC0415

        asset_id = self.asset_id

        asset_kind = self.asset_kind

        association = self.association

        document_id: None | str
        if isinstance(self.document_id, UUID):
            document_id = str(self.document_id)
        else:
            document_id = self.document_id

        locator: dict[str, Any] | None
        if isinstance(self.locator, EntitySourceLocatorType0):
            locator = self.locator.to_dict()
        else:
            locator = self.locator

        source_link_id: None | str
        if isinstance(self.source_link_id, UUID):
            source_link_id = str(self.source_link_id)
        else:
            source_link_id = self.source_link_id

        title: None | str
        title = self.title

        url: None | str
        url = self.url

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "asset_id": asset_id,
                "asset_kind": asset_kind,
                "association": association,
                "document_id": document_id,
                "locator": locator,
                "source_link_id": source_link_id,
                "title": title,
                "url": url,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.entity_source_locator_type_0 import EntitySourceLocatorType0  # noqa: PLC0415

        d = dict(src_dict)
        asset_id = d.pop("asset_id")

        asset_kind = d.pop("asset_kind")

        association = d.pop("association")

        def _parse_document_id(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                document_id_type_0 = UUID(data)

                return document_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        document_id = _parse_document_id(d.pop("document_id"))

        def _parse_locator(data: object) -> EntitySourceLocatorType0 | None:
            if data is None:
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                locator_type_0 = EntitySourceLocatorType0.from_dict(data)

                return locator_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(EntitySourceLocatorType0 | None, data)

        locator = _parse_locator(d.pop("locator"))

        def _parse_source_link_id(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                source_link_id_type_0 = UUID(data)

                return source_link_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        source_link_id = _parse_source_link_id(d.pop("source_link_id"))

        def _parse_title(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        title = _parse_title(d.pop("title"))

        def _parse_url(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        url = _parse_url(d.pop("url"))

        entity_source = cls(
            asset_id=asset_id,
            asset_kind=asset_kind,
            association=association,
            document_id=document_id,
            locator=locator,
            source_link_id=source_link_id,
            title=title,
            url=url,
        )

        entity_source.additional_properties = d
        return entity_source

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
