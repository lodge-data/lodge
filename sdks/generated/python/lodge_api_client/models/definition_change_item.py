from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.definition_change_item_action import DefinitionChangeItemAction

if TYPE_CHECKING:
    from ..models.definition_change_item_template_type_0 import DefinitionChangeItemTemplateType0
    from ..models.definition_change_item_yours_type_0 import DefinitionChangeItemYoursType0


T = TypeVar("T", bound="DefinitionChangeItem")


@_attrs_define
class DefinitionChangeItem:
    """
    Attributes:
        action (DefinitionChangeItemAction):
        installed_id (None | UUID):
        kind (str):
        missing (list[str]):
        name (str):
        source_id (UUID): The template's id for the definition.
        summary (str):
        template (DefinitionChangeItemTemplateType0 | None): The template's new definition.
        yours (DefinitionChangeItemYoursType0 | None): Your definition, for a conflict.
    """

    action: DefinitionChangeItemAction
    installed_id: None | UUID
    kind: str
    missing: list[str]
    name: str
    source_id: UUID
    summary: str
    template: DefinitionChangeItemTemplateType0 | None
    yours: DefinitionChangeItemYoursType0 | None
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.definition_change_item_template_type_0 import DefinitionChangeItemTemplateType0  # noqa: PLC0415
        from ..models.definition_change_item_yours_type_0 import DefinitionChangeItemYoursType0  # noqa: PLC0415

        action = self.action.value

        installed_id: None | str
        if isinstance(self.installed_id, UUID):
            installed_id = str(self.installed_id)
        else:
            installed_id = self.installed_id

        kind = self.kind

        missing = self.missing

        name = self.name

        source_id = str(self.source_id)

        summary = self.summary

        template: dict[str, Any] | None
        if isinstance(self.template, DefinitionChangeItemTemplateType0):
            template = self.template.to_dict()
        else:
            template = self.template

        yours: dict[str, Any] | None
        if isinstance(self.yours, DefinitionChangeItemYoursType0):
            yours = self.yours.to_dict()
        else:
            yours = self.yours

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "action": action,
                "installed_id": installed_id,
                "kind": kind,
                "missing": missing,
                "name": name,
                "source_id": source_id,
                "summary": summary,
                "template": template,
                "yours": yours,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.definition_change_item_template_type_0 import DefinitionChangeItemTemplateType0  # noqa: PLC0415
        from ..models.definition_change_item_yours_type_0 import DefinitionChangeItemYoursType0  # noqa: PLC0415

        d = dict(src_dict)
        action = DefinitionChangeItemAction(d.pop("action"))

        def _parse_installed_id(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                installed_id_type_0 = UUID(data)

                return installed_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        installed_id = _parse_installed_id(d.pop("installed_id"))

        kind = d.pop("kind")

        missing = cast(list[str], d.pop("missing"))

        name = d.pop("name")

        source_id = UUID(d.pop("source_id"))

        summary = d.pop("summary")

        def _parse_template(data: object) -> DefinitionChangeItemTemplateType0 | None:
            if data is None:
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                template_type_0 = DefinitionChangeItemTemplateType0.from_dict(data)

                return template_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(DefinitionChangeItemTemplateType0 | None, data)

        template = _parse_template(d.pop("template"))

        def _parse_yours(data: object) -> DefinitionChangeItemYoursType0 | None:
            if data is None:
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                yours_type_0 = DefinitionChangeItemYoursType0.from_dict(data)

                return yours_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(DefinitionChangeItemYoursType0 | None, data)

        yours = _parse_yours(d.pop("yours"))

        definition_change_item = cls(
            action=action,
            installed_id=installed_id,
            kind=kind,
            missing=missing,
            name=name,
            source_id=source_id,
            summary=summary,
            template=template,
            yours=yours,
        )

        definition_change_item.additional_properties = d
        return definition_change_item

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
