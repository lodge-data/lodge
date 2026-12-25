from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.installable_app_template_category_type_0 import InstallableAppTemplateCategoryType0

if TYPE_CHECKING:
    from ..models.entity_type_socket import EntityTypeSocket
    from ..models.relationship_type_socket import RelationshipTypeSocket
    from ..models.template_contents import TemplateContents
    from ..models.template_screenshot import TemplateScreenshot


T = TypeVar("T", bound="InstallableAppTemplate")


@_attrs_define
class InstallableAppTemplate:
    """
    Attributes:
        category (InstallableAppTemplateCategoryType0 | None):
        contents (TemplateContents): Names of what an install creates besides the app and the types.
        description (None | str):
        entity_types (list[EntityTypeSocket]):
        id (UUID):
        name (str):
        organization_name (None | str):
        project_id (UUID):
        published_at (datetime.datetime):
        relationship_types (list[RelationshipTypeSocket]):
        screenshots (list[TemplateScreenshot]): In listing order, cover first.
        version (int): The latest published version, 1 for the first publish.
        visibility (str):
    """

    category: InstallableAppTemplateCategoryType0 | None
    contents: TemplateContents
    description: None | str
    entity_types: list[EntityTypeSocket]
    id: UUID
    name: str
    organization_name: None | str
    project_id: UUID
    published_at: datetime.datetime
    relationship_types: list[RelationshipTypeSocket]
    screenshots: list[TemplateScreenshot]
    version: int
    visibility: str
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        category: None | str
        if isinstance(self.category, InstallableAppTemplateCategoryType0):
            category = self.category.value
        else:
            category = self.category

        contents = self.contents.to_dict()

        description: None | str
        description = self.description

        entity_types = []
        for entity_types_item_data in self.entity_types:
            entity_types_item = entity_types_item_data.to_dict()
            entity_types.append(entity_types_item)

        id = str(self.id)

        name = self.name

        organization_name: None | str
        organization_name = self.organization_name

        project_id = str(self.project_id)

        published_at = self.published_at.isoformat()

        relationship_types = []
        for relationship_types_item_data in self.relationship_types:
            relationship_types_item = relationship_types_item_data.to_dict()
            relationship_types.append(relationship_types_item)

        screenshots = []
        for screenshots_item_data in self.screenshots:
            screenshots_item = screenshots_item_data.to_dict()
            screenshots.append(screenshots_item)

        version = self.version

        visibility = self.visibility

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "category": category,
                "contents": contents,
                "description": description,
                "entity_types": entity_types,
                "id": id,
                "name": name,
                "organization_name": organization_name,
                "project_id": project_id,
                "published_at": published_at,
                "relationship_types": relationship_types,
                "screenshots": screenshots,
                "version": version,
                "visibility": visibility,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.entity_type_socket import EntityTypeSocket  # noqa: PLC0415
        from ..models.relationship_type_socket import RelationshipTypeSocket  # noqa: PLC0415
        from ..models.template_contents import TemplateContents  # noqa: PLC0415
        from ..models.template_screenshot import TemplateScreenshot  # noqa: PLC0415

        d = dict(src_dict)

        def _parse_category(data: object) -> InstallableAppTemplateCategoryType0 | None:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                category_type_0 = InstallableAppTemplateCategoryType0(data)

                return category_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(InstallableAppTemplateCategoryType0 | None, data)

        category = _parse_category(d.pop("category"))

        contents = TemplateContents.from_dict(d.pop("contents"))

        def _parse_description(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        description = _parse_description(d.pop("description"))

        entity_types = []
        _entity_types = d.pop("entity_types")
        for entity_types_item_data in _entity_types:
            entity_types_item = EntityTypeSocket.from_dict(entity_types_item_data)

            entity_types.append(entity_types_item)

        id = UUID(d.pop("id"))

        name = d.pop("name")

        def _parse_organization_name(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        organization_name = _parse_organization_name(d.pop("organization_name"))

        project_id = UUID(d.pop("project_id"))

        published_at = datetime.datetime.fromisoformat(d.pop("published_at"))

        relationship_types = []
        _relationship_types = d.pop("relationship_types")
        for relationship_types_item_data in _relationship_types:
            relationship_types_item = RelationshipTypeSocket.from_dict(relationship_types_item_data)

            relationship_types.append(relationship_types_item)

        screenshots = []
        _screenshots = d.pop("screenshots")
        for screenshots_item_data in _screenshots:
            screenshots_item = TemplateScreenshot.from_dict(screenshots_item_data)

            screenshots.append(screenshots_item)

        version = d.pop("version")

        visibility = d.pop("visibility")

        installable_app_template = cls(
            category=category,
            contents=contents,
            description=description,
            entity_types=entity_types,
            id=id,
            name=name,
            organization_name=organization_name,
            project_id=project_id,
            published_at=published_at,
            relationship_types=relationship_types,
            screenshots=screenshots,
            version=version,
            visibility=visibility,
        )

        installable_app_template.additional_properties = d
        return installable_app_template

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
