from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.review_package_action_row import ReviewPackageActionRow


T = TypeVar("T", bound="ReviewPackageActionImportBody")


@_attrs_define
class ReviewPackageActionImportBody:
    """
    Attributes:
        actions (list[ReviewPackageActionRow]):
        project_id (UUID):
        apply (bool | Unset):  Default: False.
        batch_id (None | str | Unset):
    """

    actions: list[ReviewPackageActionRow]
    project_id: UUID
    apply: bool | Unset = False
    batch_id: None | str | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        actions = []
        for actions_item_data in self.actions:
            actions_item = actions_item_data.to_dict()
            actions.append(actions_item)

        project_id = str(self.project_id)

        apply = self.apply

        batch_id: None | str | Unset
        if isinstance(self.batch_id, Unset):
            batch_id = UNSET
        else:
            batch_id = self.batch_id

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "actions": actions,
                "project_id": project_id,
            }
        )
        if apply is not UNSET:
            field_dict["apply"] = apply
        if batch_id is not UNSET:
            field_dict["batch_id"] = batch_id

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.review_package_action_row import ReviewPackageActionRow  # noqa: PLC0415

        d = dict(src_dict)
        actions = []
        _actions = d.pop("actions")
        for actions_item_data in _actions:
            actions_item = ReviewPackageActionRow.from_dict(actions_item_data)

            actions.append(actions_item)

        project_id = UUID(d.pop("project_id"))

        apply = d.pop("apply", UNSET)

        def _parse_batch_id(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        batch_id = _parse_batch_id(d.pop("batch_id", UNSET))

        review_package_action_import_body = cls(
            actions=actions,
            project_id=project_id,
            apply=apply,
            batch_id=batch_id,
        )

        review_package_action_import_body.additional_properties = d
        return review_package_action_import_body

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
