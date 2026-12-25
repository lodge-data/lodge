from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

if TYPE_CHECKING:
    from ..models.app_template_update_result_files import AppTemplateUpdateResultFiles
    from ..models.app_template_update_result_installed_item import AppTemplateUpdateResultInstalledItem
    from ..models.definition_change_item import DefinitionChangeItem
    from ..models.type_change_item import TypeChangeItem


T = TypeVar("T", bound="AppTemplateUpdateResult")


@_attrs_define
class AppTemplateUpdateResult:
    """
    Attributes:
        app_revision (int):
        files (AppTemplateUpdateResultFiles): Path -> what the update did to it.
        fit_prompt (None | str): When something needs fit or review: the first message of an agent conversation that
            finishes the update.
        from_version (int):
        installed (list[AppTemplateUpdateResultInstalledItem]):
        kept (list[str]):
        needs_fit (list[DefinitionChangeItem]):
        review (list[DefinitionChangeItem]):
        to_version (int):
        type_changes (list[TypeChangeItem]):
        updated (list[str]):
        updated_at (datetime.datetime):
    """

    app_revision: int
    files: AppTemplateUpdateResultFiles
    fit_prompt: None | str
    from_version: int
    installed: list[AppTemplateUpdateResultInstalledItem]
    kept: list[str]
    needs_fit: list[DefinitionChangeItem]
    review: list[DefinitionChangeItem]
    to_version: int
    type_changes: list[TypeChangeItem]
    updated: list[str]
    updated_at: datetime.datetime
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        app_revision = self.app_revision

        files = self.files.to_dict()

        fit_prompt: None | str
        fit_prompt = self.fit_prompt

        from_version = self.from_version

        installed = []
        for installed_item_data in self.installed:
            installed_item = installed_item_data.to_dict()
            installed.append(installed_item)

        kept = self.kept

        needs_fit = []
        for needs_fit_item_data in self.needs_fit:
            needs_fit_item = needs_fit_item_data.to_dict()
            needs_fit.append(needs_fit_item)

        review = []
        for review_item_data in self.review:
            review_item = review_item_data.to_dict()
            review.append(review_item)

        to_version = self.to_version

        type_changes = []
        for type_changes_item_data in self.type_changes:
            type_changes_item = type_changes_item_data.to_dict()
            type_changes.append(type_changes_item)

        updated = self.updated

        updated_at = self.updated_at.isoformat()

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "app_revision": app_revision,
                "files": files,
                "fit_prompt": fit_prompt,
                "from_version": from_version,
                "installed": installed,
                "kept": kept,
                "needs_fit": needs_fit,
                "review": review,
                "to_version": to_version,
                "type_changes": type_changes,
                "updated": updated,
                "updated_at": updated_at,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.app_template_update_result_files import AppTemplateUpdateResultFiles  # noqa: PLC0415
        from ..models.app_template_update_result_installed_item import AppTemplateUpdateResultInstalledItem  # noqa: PLC0415
        from ..models.definition_change_item import DefinitionChangeItem  # noqa: PLC0415
        from ..models.type_change_item import TypeChangeItem  # noqa: PLC0415

        d = dict(src_dict)
        app_revision = d.pop("app_revision")

        files = AppTemplateUpdateResultFiles.from_dict(d.pop("files"))

        def _parse_fit_prompt(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        fit_prompt = _parse_fit_prompt(d.pop("fit_prompt"))

        from_version = d.pop("from_version")

        installed = []
        _installed = d.pop("installed")
        for installed_item_data in _installed:
            installed_item = AppTemplateUpdateResultInstalledItem.from_dict(installed_item_data)

            installed.append(installed_item)

        kept = cast(list[str], d.pop("kept"))

        needs_fit = []
        _needs_fit = d.pop("needs_fit")
        for needs_fit_item_data in _needs_fit:
            needs_fit_item = DefinitionChangeItem.from_dict(needs_fit_item_data)

            needs_fit.append(needs_fit_item)

        review = []
        _review = d.pop("review")
        for review_item_data in _review:
            review_item = DefinitionChangeItem.from_dict(review_item_data)

            review.append(review_item)

        to_version = d.pop("to_version")

        type_changes = []
        _type_changes = d.pop("type_changes")
        for type_changes_item_data in _type_changes:
            type_changes_item = TypeChangeItem.from_dict(type_changes_item_data)

            type_changes.append(type_changes_item)

        updated = cast(list[str], d.pop("updated"))

        updated_at = datetime.datetime.fromisoformat(d.pop("updated_at"))

        app_template_update_result = cls(
            app_revision=app_revision,
            files=files,
            fit_prompt=fit_prompt,
            from_version=from_version,
            installed=installed,
            kept=kept,
            needs_fit=needs_fit,
            review=review,
            to_version=to_version,
            type_changes=type_changes,
            updated=updated,
            updated_at=updated_at,
        )

        app_template_update_result.additional_properties = d
        return app_template_update_result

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
