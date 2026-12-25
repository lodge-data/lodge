from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

if TYPE_CHECKING:
    from ..models.app_template_install_result_created import AppTemplateInstallResultCreated
    from ..models.needs_fit_item import NeedsFitItem


T = TypeVar("T", bound="AppTemplateInstallResult")


@_attrs_define
class AppTemplateInstallResult:
    """
    Attributes:
        app_workspace_id (UUID):
        created (AppTemplateInstallResultCreated): How many of each kind the install created.
        fit_prompt (str): The first message of the fit pass agent conversation.
        install_id (UUID):
        needs_fit (list[NeedsFitItem]):
    """

    app_workspace_id: UUID
    created: AppTemplateInstallResultCreated
    fit_prompt: str
    install_id: UUID
    needs_fit: list[NeedsFitItem]
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        app_workspace_id = str(self.app_workspace_id)

        created = self.created.to_dict()

        fit_prompt = self.fit_prompt

        install_id = str(self.install_id)

        needs_fit = []
        for needs_fit_item_data in self.needs_fit:
            needs_fit_item = needs_fit_item_data.to_dict()
            needs_fit.append(needs_fit_item)

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "app_workspace_id": app_workspace_id,
                "created": created,
                "fit_prompt": fit_prompt,
                "install_id": install_id,
                "needs_fit": needs_fit,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.app_template_install_result_created import AppTemplateInstallResultCreated  # noqa: PLC0415
        from ..models.needs_fit_item import NeedsFitItem  # noqa: PLC0415

        d = dict(src_dict)
        app_workspace_id = UUID(d.pop("app_workspace_id"))

        created = AppTemplateInstallResultCreated.from_dict(d.pop("created"))

        fit_prompt = d.pop("fit_prompt")

        install_id = UUID(d.pop("install_id"))

        needs_fit = []
        _needs_fit = d.pop("needs_fit")
        for needs_fit_item_data in _needs_fit:
            needs_fit_item = NeedsFitItem.from_dict(needs_fit_item_data)

            needs_fit.append(needs_fit_item)

        app_template_install_result = cls(
            app_workspace_id=app_workspace_id,
            created=created,
            fit_prompt=fit_prompt,
            install_id=install_id,
            needs_fit=needs_fit,
        )

        app_template_install_result.additional_properties = d
        return app_template_install_result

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
