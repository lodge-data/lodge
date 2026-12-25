from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.app_template_card_category_type_0 import AppTemplateCardCategoryType0

T = TypeVar("T", bound="AppTemplateCard")


@_attrs_define
class AppTemplateCard:
    """
    Attributes:
        category (AppTemplateCardCategoryType0 | None):
        description (None | str):
        id (UUID):
        name (str):
        project_id (UUID):
        published_at (datetime.datetime):
        version (int): The latest published version, 1 for the first publish.
        visibility (str):
    """

    category: AppTemplateCardCategoryType0 | None
    description: None | str
    id: UUID
    name: str
    project_id: UUID
    published_at: datetime.datetime
    version: int
    visibility: str
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        category: None | str
        if isinstance(self.category, AppTemplateCardCategoryType0):
            category = self.category.value
        else:
            category = self.category

        description: None | str
        description = self.description

        id = str(self.id)

        name = self.name

        project_id = str(self.project_id)

        published_at = self.published_at.isoformat()

        version = self.version

        visibility = self.visibility

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "category": category,
                "description": description,
                "id": id,
                "name": name,
                "project_id": project_id,
                "published_at": published_at,
                "version": version,
                "visibility": visibility,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)

        def _parse_category(data: object) -> AppTemplateCardCategoryType0 | None:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                category_type_0 = AppTemplateCardCategoryType0(data)

                return category_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(AppTemplateCardCategoryType0 | None, data)

        category = _parse_category(d.pop("category"))

        def _parse_description(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        description = _parse_description(d.pop("description"))

        id = UUID(d.pop("id"))

        name = d.pop("name")

        project_id = UUID(d.pop("project_id"))

        published_at = datetime.datetime.fromisoformat(d.pop("published_at"))

        version = d.pop("version")

        visibility = d.pop("visibility")

        app_template_card = cls(
            category=category,
            description=description,
            id=id,
            name=name,
            project_id=project_id,
            published_at=published_at,
            version=version,
            visibility=visibility,
        )

        app_template_card.additional_properties = d
        return app_template_card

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
