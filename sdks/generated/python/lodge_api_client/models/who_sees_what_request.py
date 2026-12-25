from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define

from ..models.who_sees_what_request_principal_kind_type_0 import WhoSeesWhatRequestPrincipalKindType0
from ..models.who_sees_what_request_view import WhoSeesWhatRequestView
from ..types import UNSET, Unset

T = TypeVar("T", bound="WhoSeesWhatRequest")


@_attrs_define
class WhoSeesWhatRequest:
    """
    Attributes:
        change_set_id (None | Unset | UUID):
        group (None | str | Unset):
        principal_id (None | str | Unset):
        principal_kind (None | Unset | WhoSeesWhatRequestPrincipalKindType0):
        record_id (None | Unset | UUID):
        view (WhoSeesWhatRequestView | Unset):  Default: WhoSeesWhatRequestView.SUMMARY.
    """

    change_set_id: None | Unset | UUID = UNSET
    group: None | str | Unset = UNSET
    principal_id: None | str | Unset = UNSET
    principal_kind: None | Unset | WhoSeesWhatRequestPrincipalKindType0 = UNSET
    record_id: None | Unset | UUID = UNSET
    view: WhoSeesWhatRequestView | Unset = WhoSeesWhatRequestView.SUMMARY

    def to_dict(self) -> dict[str, Any]:
        change_set_id: None | str | Unset
        if isinstance(self.change_set_id, Unset):
            change_set_id = UNSET
        elif isinstance(self.change_set_id, UUID):
            change_set_id = str(self.change_set_id)
        else:
            change_set_id = self.change_set_id

        group: None | str | Unset
        if isinstance(self.group, Unset):
            group = UNSET
        else:
            group = self.group

        principal_id: None | str | Unset
        if isinstance(self.principal_id, Unset):
            principal_id = UNSET
        else:
            principal_id = self.principal_id

        principal_kind: None | str | Unset
        if isinstance(self.principal_kind, Unset):
            principal_kind = UNSET
        elif isinstance(self.principal_kind, WhoSeesWhatRequestPrincipalKindType0):
            principal_kind = self.principal_kind.value
        else:
            principal_kind = self.principal_kind

        record_id: None | str | Unset
        if isinstance(self.record_id, Unset):
            record_id = UNSET
        elif isinstance(self.record_id, UUID):
            record_id = str(self.record_id)
        else:
            record_id = self.record_id

        view: str | Unset = UNSET
        if not isinstance(self.view, Unset):
            view = self.view.value

        field_dict: dict[str, Any] = {}

        field_dict.update({})
        if change_set_id is not UNSET:
            field_dict["change_set_id"] = change_set_id
        if group is not UNSET:
            field_dict["group"] = group
        if principal_id is not UNSET:
            field_dict["principal_id"] = principal_id
        if principal_kind is not UNSET:
            field_dict["principal_kind"] = principal_kind
        if record_id is not UNSET:
            field_dict["record_id"] = record_id
        if view is not UNSET:
            field_dict["view"] = view

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)

        def _parse_change_set_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                change_set_id_type_0 = UUID(data)

                return change_set_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        change_set_id = _parse_change_set_id(d.pop("change_set_id", UNSET))

        def _parse_group(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        group = _parse_group(d.pop("group", UNSET))

        def _parse_principal_id(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        principal_id = _parse_principal_id(d.pop("principal_id", UNSET))

        def _parse_principal_kind(data: object) -> None | Unset | WhoSeesWhatRequestPrincipalKindType0:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                principal_kind_type_0 = WhoSeesWhatRequestPrincipalKindType0(data)

                return principal_kind_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | WhoSeesWhatRequestPrincipalKindType0, data)

        principal_kind = _parse_principal_kind(d.pop("principal_kind", UNSET))

        def _parse_record_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                record_id_type_0 = UUID(data)

                return record_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        record_id = _parse_record_id(d.pop("record_id", UNSET))

        _view = d.pop("view", UNSET)
        view: WhoSeesWhatRequestView | Unset
        if isinstance(_view, Unset):
            view = UNSET
        else:
            view = WhoSeesWhatRequestView(_view)

        who_sees_what_request = cls(
            change_set_id=change_set_id,
            group=group,
            principal_id=principal_id,
            principal_kind=principal_kind,
            record_id=record_id,
            view=view,
        )

        return who_sees_what_request
