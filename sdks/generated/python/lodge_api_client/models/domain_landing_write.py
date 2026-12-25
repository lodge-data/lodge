from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define

from ..models.domain_landing_write_opens import DomainLandingWriteOpens
from ..types import UNSET, Unset

T = TypeVar("T", bound="DomainLandingWrite")


@_attrs_define
class DomainLandingWrite:
    """
    Attributes:
        path (str):
        app_workspace_id (None | Unset | UUID):
        opens (DomainLandingWriteOpens | Unset):  Default: DomainLandingWriteOpens.APP.
    """

    path: str
    app_workspace_id: None | Unset | UUID = UNSET
    opens: DomainLandingWriteOpens | Unset = DomainLandingWriteOpens.APP

    def to_dict(self) -> dict[str, Any]:
        path = self.path

        app_workspace_id: None | str | Unset
        if isinstance(self.app_workspace_id, Unset):
            app_workspace_id = UNSET
        elif isinstance(self.app_workspace_id, UUID):
            app_workspace_id = str(self.app_workspace_id)
        else:
            app_workspace_id = self.app_workspace_id

        opens: str | Unset = UNSET
        if not isinstance(self.opens, Unset):
            opens = self.opens.value

        field_dict: dict[str, Any] = {}

        field_dict.update(
            {
                "path": path,
            }
        )
        if app_workspace_id is not UNSET:
            field_dict["app_workspace_id"] = app_workspace_id
        if opens is not UNSET:
            field_dict["opens"] = opens

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        path = d.pop("path")

        def _parse_app_workspace_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                app_workspace_id_type_0 = UUID(data)

                return app_workspace_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        app_workspace_id = _parse_app_workspace_id(d.pop("app_workspace_id", UNSET))

        _opens = d.pop("opens", UNSET)
        opens: DomainLandingWriteOpens | Unset
        if isinstance(_opens, Unset):
            opens = UNSET
        else:
            opens = DomainLandingWriteOpens(_opens)

        domain_landing_write = cls(
            path=path,
            app_workspace_id=app_workspace_id,
            opens=opens,
        )

        return domain_landing_write
