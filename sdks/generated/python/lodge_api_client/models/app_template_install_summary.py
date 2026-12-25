from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.app_template_install_summary_template_status import AppTemplateInstallSummaryTemplateStatus

T = TypeVar("T", bound="AppTemplateInstallSummary")


@_attrs_define
class AppTemplateInstallSummary:
    """
    Attributes:
        app_name (str):
        app_workspace_id (UUID):
        id (UUID):
        installed_at (datetime.datetime):
        last_updated_at (datetime.datetime | None):
        latest_version (int | None): The latest version, when available.
        template_id (None | UUID):
        template_name (None | str):
        template_status (AppTemplateInstallSummaryTemplateStatus): available: still published and installable here.
            unpublished: archived or no longer visible to this project. deleted: the template project is gone.
        update_available (bool):
        version (int | None): The template version the app is on.
    """

    app_name: str
    app_workspace_id: UUID
    id: UUID
    installed_at: datetime.datetime
    last_updated_at: datetime.datetime | None
    latest_version: int | None
    template_id: None | UUID
    template_name: None | str
    template_status: AppTemplateInstallSummaryTemplateStatus
    update_available: bool
    version: int | None
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        app_name = self.app_name

        app_workspace_id = str(self.app_workspace_id)

        id = str(self.id)

        installed_at = self.installed_at.isoformat()

        last_updated_at: None | str
        if isinstance(self.last_updated_at, datetime.datetime):
            last_updated_at = self.last_updated_at.isoformat()
        else:
            last_updated_at = self.last_updated_at

        latest_version: int | None
        latest_version = self.latest_version

        template_id: None | str
        if isinstance(self.template_id, UUID):
            template_id = str(self.template_id)
        else:
            template_id = self.template_id

        template_name: None | str
        template_name = self.template_name

        template_status = self.template_status.value

        update_available = self.update_available

        version: int | None
        version = self.version

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "app_name": app_name,
                "app_workspace_id": app_workspace_id,
                "id": id,
                "installed_at": installed_at,
                "last_updated_at": last_updated_at,
                "latest_version": latest_version,
                "template_id": template_id,
                "template_name": template_name,
                "template_status": template_status,
                "update_available": update_available,
                "version": version,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        app_name = d.pop("app_name")

        app_workspace_id = UUID(d.pop("app_workspace_id"))

        id = UUID(d.pop("id"))

        installed_at = datetime.datetime.fromisoformat(d.pop("installed_at"))

        def _parse_last_updated_at(data: object) -> datetime.datetime | None:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                last_updated_at_type_0 = datetime.datetime.fromisoformat(data)

                return last_updated_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None, data)

        last_updated_at = _parse_last_updated_at(d.pop("last_updated_at"))

        def _parse_latest_version(data: object) -> int | None:
            if data is None:
                return data
            return cast(int | None, data)

        latest_version = _parse_latest_version(d.pop("latest_version"))

        def _parse_template_id(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                template_id_type_0 = UUID(data)

                return template_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        template_id = _parse_template_id(d.pop("template_id"))

        def _parse_template_name(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        template_name = _parse_template_name(d.pop("template_name"))

        template_status = AppTemplateInstallSummaryTemplateStatus(d.pop("template_status"))

        update_available = d.pop("update_available")

        def _parse_version(data: object) -> int | None:
            if data is None:
                return data
            return cast(int | None, data)

        version = _parse_version(d.pop("version"))

        app_template_install_summary = cls(
            app_name=app_name,
            app_workspace_id=app_workspace_id,
            id=id,
            installed_at=installed_at,
            last_updated_at=last_updated_at,
            latest_version=latest_version,
            template_id=template_id,
            template_name=template_name,
            template_status=template_status,
            update_available=update_available,
            version=version,
        )

        app_template_install_summary.additional_properties = d
        return app_template_install_summary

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
