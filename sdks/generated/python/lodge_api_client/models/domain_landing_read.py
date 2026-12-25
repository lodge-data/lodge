from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.domain_landing_read_opens import DomainLandingReadOpens

T = TypeVar("T", bound="DomainLandingRead")


@_attrs_define
class DomainLandingRead:
    """
    Attributes:
        app_name (None | str):
        app_workspace_id (None | UUID):
        id (UUID):
        live (bool):
        opens (DomainLandingReadOpens):
        path (str):
    """

    app_name: None | str
    app_workspace_id: None | UUID
    id: UUID
    live: bool
    opens: DomainLandingReadOpens
    path: str
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        app_name: None | str
        app_name = self.app_name

        app_workspace_id: None | str
        if isinstance(self.app_workspace_id, UUID):
            app_workspace_id = str(self.app_workspace_id)
        else:
            app_workspace_id = self.app_workspace_id

        id = str(self.id)

        live = self.live

        opens = self.opens.value

        path = self.path

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "app_name": app_name,
                "app_workspace_id": app_workspace_id,
                "id": id,
                "live": live,
                "opens": opens,
                "path": path,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)

        def _parse_app_name(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        app_name = _parse_app_name(d.pop("app_name"))

        def _parse_app_workspace_id(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                app_workspace_id_type_0 = UUID(data)

                return app_workspace_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        app_workspace_id = _parse_app_workspace_id(d.pop("app_workspace_id"))

        id = UUID(d.pop("id"))

        live = d.pop("live")

        opens = DomainLandingReadOpens(d.pop("opens"))

        path = d.pop("path")

        domain_landing_read = cls(
            app_name=app_name,
            app_workspace_id=app_workspace_id,
            id=id,
            live=live,
            opens=opens,
            path=path,
        )

        domain_landing_read.additional_properties = d
        return domain_landing_read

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
