from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

if TYPE_CHECKING:
    from ..models.access_change_person_groups import AccessChangePersonGroups


T = TypeVar("T", bound="AccessChangePerson")


@_attrs_define
class AccessChangePerson:
    """
    Attributes:
        administrator (bool):
        changed (bool):
        email (None | str):
        groups (AccessChangePersonGroups): Keyed by record group.
        kind (str):
        name (str):
        principal_id (str):
        ref (str):
        role (None | str):
    """

    administrator: bool
    changed: bool
    email: None | str
    groups: AccessChangePersonGroups
    kind: str
    name: str
    principal_id: str
    ref: str
    role: None | str
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        administrator = self.administrator

        changed = self.changed

        email: None | str
        email = self.email

        groups = self.groups.to_dict()

        kind = self.kind

        name = self.name

        principal_id = self.principal_id

        ref = self.ref

        role: None | str
        role = self.role

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "administrator": administrator,
                "changed": changed,
                "email": email,
                "groups": groups,
                "kind": kind,
                "name": name,
                "principal_id": principal_id,
                "ref": ref,
                "role": role,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.access_change_person_groups import AccessChangePersonGroups  # noqa: PLC0415

        d = dict(src_dict)
        administrator = d.pop("administrator")

        changed = d.pop("changed")

        def _parse_email(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        email = _parse_email(d.pop("email"))

        groups = AccessChangePersonGroups.from_dict(d.pop("groups"))

        kind = d.pop("kind")

        name = d.pop("name")

        principal_id = d.pop("principal_id")

        ref = d.pop("ref")

        def _parse_role(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        role = _parse_role(d.pop("role"))

        access_change_person = cls(
            administrator=administrator,
            changed=changed,
            email=email,
            groups=groups,
            kind=kind,
            name=name,
            principal_id=principal_id,
            ref=ref,
            role=role,
        )

        access_change_person.additional_properties = d
        return access_change_person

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
