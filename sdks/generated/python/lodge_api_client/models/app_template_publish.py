from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.app_template_publish_category_type_0 import AppTemplatePublishCategoryType0
from ..models.app_template_publish_visibility import AppTemplatePublishVisibility
from ..types import UNSET, Unset

T = TypeVar("T", bound="AppTemplatePublish")


@_attrs_define
class AppTemplatePublish:
    """
    Attributes:
        name (str): Catalog card name.
        additional (list[UUID] | Unset):
        app_id (None | Unset | UUID):
        category (AppTemplatePublishCategoryType0 | None | Unset): The store category the template is filed under:
            sales, operations, projects, service, people, finance, inventory. Null files it under none.
        description (None | str | Unset): Catalog card description.
        reviewed_snapshot (None | str | Unset):
        visibility (AppTemplatePublishVisibility | Unset): organization: installable in this project's organization.
            everyone: installable in any organization; requires a system administrator. Default:
            AppTemplatePublishVisibility.ORGANIZATION.
    """

    name: str
    additional: list[UUID] | Unset = UNSET
    app_id: None | Unset | UUID = UNSET
    category: AppTemplatePublishCategoryType0 | None | Unset = UNSET
    description: None | str | Unset = UNSET
    reviewed_snapshot: None | str | Unset = UNSET
    visibility: AppTemplatePublishVisibility | Unset = AppTemplatePublishVisibility.ORGANIZATION
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        name = self.name

        additional: list[str] | Unset = UNSET
        if not isinstance(self.additional, Unset):
            additional = []
            for additional_item_data in self.additional:
                additional_item = str(additional_item_data)
                additional.append(additional_item)

        app_id: None | str | Unset
        if isinstance(self.app_id, Unset):
            app_id = UNSET
        elif isinstance(self.app_id, UUID):
            app_id = str(self.app_id)
        else:
            app_id = self.app_id

        category: None | str | Unset
        if isinstance(self.category, Unset):
            category = UNSET
        elif isinstance(self.category, AppTemplatePublishCategoryType0):
            category = self.category.value
        else:
            category = self.category

        description: None | str | Unset
        if isinstance(self.description, Unset):
            description = UNSET
        else:
            description = self.description

        reviewed_snapshot: None | str | Unset
        if isinstance(self.reviewed_snapshot, Unset):
            reviewed_snapshot = UNSET
        else:
            reviewed_snapshot = self.reviewed_snapshot

        visibility: str | Unset = UNSET
        if not isinstance(self.visibility, Unset):
            visibility = self.visibility.value

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "name": name,
            }
        )
        if additional is not UNSET:
            field_dict["additional"] = additional
        if app_id is not UNSET:
            field_dict["app_id"] = app_id
        if category is not UNSET:
            field_dict["category"] = category
        if description is not UNSET:
            field_dict["description"] = description
        if reviewed_snapshot is not UNSET:
            field_dict["reviewed_snapshot"] = reviewed_snapshot
        if visibility is not UNSET:
            field_dict["visibility"] = visibility

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        name = d.pop("name")

        _additional = d.pop("additional", UNSET)
        additional: list[UUID] | Unset = UNSET
        if _additional is not UNSET:
            additional = []
            for additional_item_data in _additional:
                additional_item = UUID(additional_item_data)

                additional.append(additional_item)

        def _parse_app_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                app_id_type_0 = UUID(data)

                return app_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        app_id = _parse_app_id(d.pop("app_id", UNSET))

        def _parse_category(data: object) -> AppTemplatePublishCategoryType0 | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                category_type_0 = AppTemplatePublishCategoryType0(data)

                return category_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(AppTemplatePublishCategoryType0 | None | Unset, data)

        category = _parse_category(d.pop("category", UNSET))

        def _parse_description(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        description = _parse_description(d.pop("description", UNSET))

        def _parse_reviewed_snapshot(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        reviewed_snapshot = _parse_reviewed_snapshot(d.pop("reviewed_snapshot", UNSET))

        _visibility = d.pop("visibility", UNSET)
        visibility: AppTemplatePublishVisibility | Unset
        if isinstance(_visibility, Unset):
            visibility = UNSET
        else:
            visibility = AppTemplatePublishVisibility(_visibility)

        app_template_publish = cls(
            name=name,
            additional=additional,
            app_id=app_id,
            category=category,
            description=description,
            reviewed_snapshot=reviewed_snapshot,
            visibility=visibility,
        )

        app_template_publish.additional_properties = d
        return app_template_publish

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
