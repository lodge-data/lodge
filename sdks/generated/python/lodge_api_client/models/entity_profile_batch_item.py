from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.entity_profile_batch_item_properties_type_0 import EntityProfileBatchItemPropertiesType0


T = TypeVar("T", bound="EntityProfileBatchItem")


@_attrs_define
class EntityProfileBatchItem:
    """
    Attributes:
        entity_id (UUID):
        aliases (list[str] | None | Unset):
        corrects (list[str] | None | Unset): Properties whose new value fixes a mistake in the value they replace. A
            flat value that would replace a different one is refused unless named here: a fact that changed over time is
            written dated instead, so the earlier value is kept.
        display_name (None | str | Unset):
        properties (EntityProfileBatchItemPropertiesType0 | None | Unset):
        summary (None | str | Unset):
    """

    entity_id: UUID
    aliases: list[str] | None | Unset = UNSET
    corrects: list[str] | None | Unset = UNSET
    display_name: None | str | Unset = UNSET
    properties: EntityProfileBatchItemPropertiesType0 | None | Unset = UNSET
    summary: None | str | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.entity_profile_batch_item_properties_type_0 import EntityProfileBatchItemPropertiesType0  # noqa: PLC0415

        entity_id = str(self.entity_id)

        aliases: list[str] | None | Unset
        if isinstance(self.aliases, Unset):
            aliases = UNSET
        elif isinstance(self.aliases, list):
            aliases = self.aliases

        else:
            aliases = self.aliases

        corrects: list[str] | None | Unset
        if isinstance(self.corrects, Unset):
            corrects = UNSET
        elif isinstance(self.corrects, list):
            corrects = self.corrects

        else:
            corrects = self.corrects

        display_name: None | str | Unset
        if isinstance(self.display_name, Unset):
            display_name = UNSET
        else:
            display_name = self.display_name

        properties: dict[str, Any] | None | Unset
        if isinstance(self.properties, Unset):
            properties = UNSET
        elif isinstance(self.properties, EntityProfileBatchItemPropertiesType0):
            properties = self.properties.to_dict()
        else:
            properties = self.properties

        summary: None | str | Unset
        if isinstance(self.summary, Unset):
            summary = UNSET
        else:
            summary = self.summary

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "entity_id": entity_id,
            }
        )
        if aliases is not UNSET:
            field_dict["aliases"] = aliases
        if corrects is not UNSET:
            field_dict["corrects"] = corrects
        if display_name is not UNSET:
            field_dict["display_name"] = display_name
        if properties is not UNSET:
            field_dict["properties"] = properties
        if summary is not UNSET:
            field_dict["summary"] = summary

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.entity_profile_batch_item_properties_type_0 import EntityProfileBatchItemPropertiesType0  # noqa: PLC0415

        d = dict(src_dict)
        entity_id = UUID(d.pop("entity_id"))

        def _parse_aliases(data: object) -> list[str] | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, list):
                    raise TypeError()
                aliases_type_0 = cast(list[str], data)

                return aliases_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[str] | None | Unset, data)

        aliases = _parse_aliases(d.pop("aliases", UNSET))

        def _parse_corrects(data: object) -> list[str] | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, list):
                    raise TypeError()
                corrects_type_0 = cast(list[str], data)

                return corrects_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[str] | None | Unset, data)

        corrects = _parse_corrects(d.pop("corrects", UNSET))

        def _parse_display_name(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        display_name = _parse_display_name(d.pop("display_name", UNSET))

        def _parse_properties(data: object) -> EntityProfileBatchItemPropertiesType0 | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                properties_type_0 = EntityProfileBatchItemPropertiesType0.from_dict(data)

                return properties_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(EntityProfileBatchItemPropertiesType0 | None | Unset, data)

        properties = _parse_properties(d.pop("properties", UNSET))

        def _parse_summary(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        summary = _parse_summary(d.pop("summary", UNSET))

        entity_profile_batch_item = cls(
            entity_id=entity_id,
            aliases=aliases,
            corrects=corrects,
            display_name=display_name,
            properties=properties,
            summary=summary,
        )

        entity_profile_batch_item.additional_properties = d
        return entity_profile_batch_item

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
