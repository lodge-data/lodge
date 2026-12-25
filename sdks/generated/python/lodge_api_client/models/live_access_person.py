from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.live_access_person_groups_type_0 import LiveAccessPersonGroupsType0


T = TypeVar("T", bound="LiveAccessPerson")


@_attrs_define
class LiveAccessPerson:
    """One person: their counts in the summary, or whether they open the record.

    Attributes:
        name (str):
        ref (str):
        role (None | str):
        administrator (bool | None | Unset):
        can_open (bool | None | Unset): Record view.
        email (None | str | Unset):
        groups (LiveAccessPersonGroupsType0 | None | Unset): Summary view: counts keyed by record group.
        kind (None | str | Unset):
        principal_id (None | str | Unset):
        reason (None | str | Unset): Record view: why, in one line.
    """

    name: str
    ref: str
    role: None | str
    administrator: bool | None | Unset = UNSET
    can_open: bool | None | Unset = UNSET
    email: None | str | Unset = UNSET
    groups: LiveAccessPersonGroupsType0 | None | Unset = UNSET
    kind: None | str | Unset = UNSET
    principal_id: None | str | Unset = UNSET
    reason: None | str | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.live_access_person_groups_type_0 import LiveAccessPersonGroupsType0  # noqa: PLC0415

        name = self.name

        ref = self.ref

        role: None | str
        role = self.role

        administrator: bool | None | Unset
        if isinstance(self.administrator, Unset):
            administrator = UNSET
        else:
            administrator = self.administrator

        can_open: bool | None | Unset
        if isinstance(self.can_open, Unset):
            can_open = UNSET
        else:
            can_open = self.can_open

        email: None | str | Unset
        if isinstance(self.email, Unset):
            email = UNSET
        else:
            email = self.email

        groups: dict[str, Any] | None | Unset
        if isinstance(self.groups, Unset):
            groups = UNSET
        elif isinstance(self.groups, LiveAccessPersonGroupsType0):
            groups = self.groups.to_dict()
        else:
            groups = self.groups

        kind: None | str | Unset
        if isinstance(self.kind, Unset):
            kind = UNSET
        else:
            kind = self.kind

        principal_id: None | str | Unset
        if isinstance(self.principal_id, Unset):
            principal_id = UNSET
        else:
            principal_id = self.principal_id

        reason: None | str | Unset
        if isinstance(self.reason, Unset):
            reason = UNSET
        else:
            reason = self.reason

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "name": name,
                "ref": ref,
                "role": role,
            }
        )
        if administrator is not UNSET:
            field_dict["administrator"] = administrator
        if can_open is not UNSET:
            field_dict["can_open"] = can_open
        if email is not UNSET:
            field_dict["email"] = email
        if groups is not UNSET:
            field_dict["groups"] = groups
        if kind is not UNSET:
            field_dict["kind"] = kind
        if principal_id is not UNSET:
            field_dict["principal_id"] = principal_id
        if reason is not UNSET:
            field_dict["reason"] = reason

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.live_access_person_groups_type_0 import LiveAccessPersonGroupsType0  # noqa: PLC0415

        d = dict(src_dict)
        name = d.pop("name")

        ref = d.pop("ref")

        def _parse_role(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        role = _parse_role(d.pop("role"))

        def _parse_administrator(data: object) -> bool | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(bool | None | Unset, data)

        administrator = _parse_administrator(d.pop("administrator", UNSET))

        def _parse_can_open(data: object) -> bool | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(bool | None | Unset, data)

        can_open = _parse_can_open(d.pop("can_open", UNSET))

        def _parse_email(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        email = _parse_email(d.pop("email", UNSET))

        def _parse_groups(data: object) -> LiveAccessPersonGroupsType0 | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                groups_type_0 = LiveAccessPersonGroupsType0.from_dict(data)

                return groups_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(LiveAccessPersonGroupsType0 | None | Unset, data)

        groups = _parse_groups(d.pop("groups", UNSET))

        def _parse_kind(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        kind = _parse_kind(d.pop("kind", UNSET))

        def _parse_principal_id(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        principal_id = _parse_principal_id(d.pop("principal_id", UNSET))

        def _parse_reason(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        reason = _parse_reason(d.pop("reason", UNSET))

        live_access_person = cls(
            name=name,
            ref=ref,
            role=role,
            administrator=administrator,
            can_open=can_open,
            email=email,
            groups=groups,
            kind=kind,
            principal_id=principal_id,
            reason=reason,
        )

        live_access_person.additional_properties = d
        return live_access_person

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
