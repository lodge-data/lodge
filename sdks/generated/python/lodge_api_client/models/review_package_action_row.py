from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.review_package_action_row_action import ReviewPackageActionRowAction
from ..types import UNSET, Unset

T = TypeVar("T", bound="ReviewPackageActionRow")


@_attrs_define
class ReviewPackageActionRow:
    """
    Attributes:
        action (ReviewPackageActionRowAction):
        decision_id (UUID):
        package_id (str): Names the review that produced this row.
        confidence (float | None | Unset):
        entity_type (None | str | Unset):
        keeper_entity_id (None | Unset | UUID): Required to accept: the decision endpoint that survives the merge.
        note (None | str | Unset):
        rationale (None | str | Unset):
    """

    action: ReviewPackageActionRowAction
    decision_id: UUID
    package_id: str
    confidence: float | None | Unset = UNSET
    entity_type: None | str | Unset = UNSET
    keeper_entity_id: None | Unset | UUID = UNSET
    note: None | str | Unset = UNSET
    rationale: None | str | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        action = self.action.value

        decision_id = str(self.decision_id)

        package_id = self.package_id

        confidence: float | None | Unset
        if isinstance(self.confidence, Unset):
            confidence = UNSET
        else:
            confidence = self.confidence

        entity_type: None | str | Unset
        if isinstance(self.entity_type, Unset):
            entity_type = UNSET
        else:
            entity_type = self.entity_type

        keeper_entity_id: None | str | Unset
        if isinstance(self.keeper_entity_id, Unset):
            keeper_entity_id = UNSET
        elif isinstance(self.keeper_entity_id, UUID):
            keeper_entity_id = str(self.keeper_entity_id)
        else:
            keeper_entity_id = self.keeper_entity_id

        note: None | str | Unset
        if isinstance(self.note, Unset):
            note = UNSET
        else:
            note = self.note

        rationale: None | str | Unset
        if isinstance(self.rationale, Unset):
            rationale = UNSET
        else:
            rationale = self.rationale

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "action": action,
                "decision_id": decision_id,
                "package_id": package_id,
            }
        )
        if confidence is not UNSET:
            field_dict["confidence"] = confidence
        if entity_type is not UNSET:
            field_dict["entity_type"] = entity_type
        if keeper_entity_id is not UNSET:
            field_dict["keeper_entity_id"] = keeper_entity_id
        if note is not UNSET:
            field_dict["note"] = note
        if rationale is not UNSET:
            field_dict["rationale"] = rationale

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        action = ReviewPackageActionRowAction(d.pop("action"))

        decision_id = UUID(d.pop("decision_id"))

        package_id = d.pop("package_id")

        def _parse_confidence(data: object) -> float | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(float | None | Unset, data)

        confidence = _parse_confidence(d.pop("confidence", UNSET))

        def _parse_entity_type(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        entity_type = _parse_entity_type(d.pop("entity_type", UNSET))

        def _parse_keeper_entity_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                keeper_entity_id_type_0 = UUID(data)

                return keeper_entity_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        keeper_entity_id = _parse_keeper_entity_id(d.pop("keeper_entity_id", UNSET))

        def _parse_note(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        note = _parse_note(d.pop("note", UNSET))

        def _parse_rationale(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        rationale = _parse_rationale(d.pop("rationale", UNSET))

        review_package_action_row = cls(
            action=action,
            decision_id=decision_id,
            package_id=package_id,
            confidence=confidence,
            entity_type=entity_type,
            keeper_entity_id=keeper_entity_id,
            note=note,
            rationale=rationale,
        )

        review_package_action_row.additional_properties = d
        return review_package_action_row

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
