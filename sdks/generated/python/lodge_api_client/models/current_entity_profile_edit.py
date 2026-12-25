from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, Literal, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.current_entity_profile_edit_properties import CurrentEntityProfileEditProperties
    from ..models.current_entity_profile_edit_source_writeback_item import CurrentEntityProfileEditSourceWritebackItem
    from ..models.entity_write_hint import EntityWriteHint
    from ..models.entity_write_storage import EntityWriteStorage


T = TypeVar("T", bound="CurrentEntityProfileEdit")


@_attrs_define
class CurrentEntityProfileEdit:
    """Current admitted fields after an edit; the full derived cache is withheld.

    Attributes:
        display_name (str):
        entity_id (UUID):
        hints (list[EntityWriteHint]):
        properties (CurrentEntityProfileEditProperties):
        stored (EntityWriteStorage): Where each property in the request was stored.
        summary (None | str):
        view (Literal['current']):
        source_writeback (list[CurrentEntityProfileEditSourceWritebackItem] | Unset): What happened to the source cells
            the edited values were read from, one item per property and mapping: status written, overwritten, unchanged, or
            not_written (kept in Lodge, listed for a retry), with the reason and where the cell is.
    """

    display_name: str
    entity_id: UUID
    hints: list[EntityWriteHint]
    properties: CurrentEntityProfileEditProperties
    stored: EntityWriteStorage
    summary: None | str
    view: Literal["current"]
    source_writeback: list[CurrentEntityProfileEditSourceWritebackItem] | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        display_name = self.display_name

        entity_id = str(self.entity_id)

        hints = []
        for hints_item_data in self.hints:
            hints_item = hints_item_data.to_dict()
            hints.append(hints_item)

        properties = self.properties.to_dict()

        stored = self.stored.to_dict()

        summary: None | str
        summary = self.summary

        view = self.view

        source_writeback: list[dict[str, Any]] | Unset = UNSET
        if not isinstance(self.source_writeback, Unset):
            source_writeback = []
            for source_writeback_item_data in self.source_writeback:
                source_writeback_item = source_writeback_item_data.to_dict()
                source_writeback.append(source_writeback_item)

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "display_name": display_name,
                "entity_id": entity_id,
                "hints": hints,
                "properties": properties,
                "stored": stored,
                "summary": summary,
                "view": view,
            }
        )
        if source_writeback is not UNSET:
            field_dict["source_writeback"] = source_writeback

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.current_entity_profile_edit_properties import CurrentEntityProfileEditProperties  # noqa: PLC0415
        from ..models.current_entity_profile_edit_source_writeback_item import (
            CurrentEntityProfileEditSourceWritebackItem,  # noqa: PLC0415
        )
        from ..models.entity_write_hint import EntityWriteHint  # noqa: PLC0415
        from ..models.entity_write_storage import EntityWriteStorage  # noqa: PLC0415

        d = dict(src_dict)
        display_name = d.pop("display_name")

        entity_id = UUID(d.pop("entity_id"))

        hints = []
        _hints = d.pop("hints")
        for hints_item_data in _hints:
            hints_item = EntityWriteHint.from_dict(hints_item_data)

            hints.append(hints_item)

        properties = CurrentEntityProfileEditProperties.from_dict(d.pop("properties"))

        stored = EntityWriteStorage.from_dict(d.pop("stored"))

        def _parse_summary(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        summary = _parse_summary(d.pop("summary"))

        view = cast(Literal["current"], d.pop("view"))
        if view != "current":
            raise ValueError(f"view must match const 'current', got '{view}'")

        _source_writeback = d.pop("source_writeback", UNSET)
        source_writeback: list[CurrentEntityProfileEditSourceWritebackItem] | Unset = UNSET
        if _source_writeback is not UNSET:
            source_writeback = []
            for source_writeback_item_data in _source_writeback:
                source_writeback_item = CurrentEntityProfileEditSourceWritebackItem.from_dict(
                    source_writeback_item_data
                )

                source_writeback.append(source_writeback_item)

        current_entity_profile_edit = cls(
            display_name=display_name,
            entity_id=entity_id,
            hints=hints,
            properties=properties,
            stored=stored,
            summary=summary,
            view=view,
            source_writeback=source_writeback,
        )

        current_entity_profile_edit.additional_properties = d
        return current_entity_profile_edit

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
