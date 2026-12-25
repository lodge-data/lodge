from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.writeback_field_status import WritebackFieldStatus
from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.writeback_problem import WritebackProblem
    from ..models.writeback_target import WritebackTarget


T = TypeVar("T", bound="WritebackField")


@_attrs_define
class WritebackField:
    """
    Attributes:
        entity_label (str):
        key (str):
        label (str):
        mapping_id (UUID):
        problems (list[WritebackProblem]):
        property_ (str):
        status (WritebackFieldStatus):
        targets (list[WritebackTarget]):
        note (None | str | Unset):
        queued (bool | Unset):  Default: False.
    """

    entity_label: str
    key: str
    label: str
    mapping_id: UUID
    problems: list[WritebackProblem]
    property_: str
    status: WritebackFieldStatus
    targets: list[WritebackTarget]
    note: None | str | Unset = UNSET
    queued: bool | Unset = False
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        entity_label = self.entity_label

        key = self.key

        label = self.label

        mapping_id = str(self.mapping_id)

        problems = []
        for problems_item_data in self.problems:
            problems_item = problems_item_data.to_dict()
            problems.append(problems_item)

        property_ = self.property_

        status = self.status.value

        targets = []
        for targets_item_data in self.targets:
            targets_item = targets_item_data.to_dict()
            targets.append(targets_item)

        note: None | str | Unset
        if isinstance(self.note, Unset):
            note = UNSET
        else:
            note = self.note

        queued = self.queued

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "entity_label": entity_label,
                "key": key,
                "label": label,
                "mapping_id": mapping_id,
                "problems": problems,
                "property": property_,
                "status": status,
                "targets": targets,
            }
        )
        if note is not UNSET:
            field_dict["note"] = note
        if queued is not UNSET:
            field_dict["queued"] = queued

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.writeback_problem import WritebackProblem  # noqa: PLC0415
        from ..models.writeback_target import WritebackTarget  # noqa: PLC0415

        d = dict(src_dict)
        entity_label = d.pop("entity_label")

        key = d.pop("key")

        label = d.pop("label")

        mapping_id = UUID(d.pop("mapping_id"))

        problems = []
        _problems = d.pop("problems")
        for problems_item_data in _problems:
            problems_item = WritebackProblem.from_dict(problems_item_data)

            problems.append(problems_item)

        property_ = d.pop("property")

        status = WritebackFieldStatus(d.pop("status"))

        targets = []
        _targets = d.pop("targets")
        for targets_item_data in _targets:
            targets_item = WritebackTarget.from_dict(targets_item_data)

            targets.append(targets_item)

        def _parse_note(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        note = _parse_note(d.pop("note", UNSET))

        queued = d.pop("queued", UNSET)

        writeback_field = cls(
            entity_label=entity_label,
            key=key,
            label=label,
            mapping_id=mapping_id,
            problems=problems,
            property_=property_,
            status=status,
            targets=targets,
            note=note,
            queued=queued,
        )

        writeback_field.additional_properties = d
        return writeback_field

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
