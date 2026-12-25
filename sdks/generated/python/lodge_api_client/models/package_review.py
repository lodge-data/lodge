from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

if TYPE_CHECKING:
    from ..models.app_template_card import AppTemplateCard
    from ..models.package_item import PackageItem


T = TypeVar("T", bound="PackageReview")


@_attrs_define
class PackageReview:
    """
    Attributes:
        additional (list[UUID]):
        digest (str):
        items (list[PackageItem]):
        problems (list[str]):
        publication (AppTemplateCard | None):
    """

    additional: list[UUID]
    digest: str
    items: list[PackageItem]
    problems: list[str]
    publication: AppTemplateCard | None
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.app_template_card import AppTemplateCard  # noqa: PLC0415

        additional = []
        for additional_item_data in self.additional:
            additional_item = str(additional_item_data)
            additional.append(additional_item)

        digest = self.digest

        items = []
        for items_item_data in self.items:
            items_item = items_item_data.to_dict()
            items.append(items_item)

        problems = self.problems

        publication: dict[str, Any] | None
        if isinstance(self.publication, AppTemplateCard):
            publication = self.publication.to_dict()
        else:
            publication = self.publication

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "additional": additional,
                "digest": digest,
                "items": items,
                "problems": problems,
                "publication": publication,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.app_template_card import AppTemplateCard  # noqa: PLC0415
        from ..models.package_item import PackageItem  # noqa: PLC0415

        d = dict(src_dict)
        additional = []
        _additional = d.pop("additional")
        for additional_item_data in _additional:
            additional_item = UUID(additional_item_data)

            additional.append(additional_item)

        digest = d.pop("digest")

        items = []
        _items = d.pop("items")
        for items_item_data in _items:
            items_item = PackageItem.from_dict(items_item_data)

            items.append(items_item)

        problems = cast(list[str], d.pop("problems"))

        def _parse_publication(data: object) -> AppTemplateCard | None:
            if data is None:
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                publication_type_0 = AppTemplateCard.from_dict(data)

                return publication_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(AppTemplateCard | None, data)

        publication = _parse_publication(d.pop("publication"))

        package_review = cls(
            additional=additional,
            digest=digest,
            items=items,
            problems=problems,
            publication=publication,
        )

        package_review.additional_properties = d
        return package_review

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
