from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.auth_user_principal_kind import AuthUserPrincipalKind
from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.auth_user_organizations import AuthUserOrganizations


T = TypeVar("T", bound="AuthUser")


@_attrs_define
class AuthUser:
    """The resolved caller identity for an authenticated request.

    ``principal_kind`` distinguishes human users (the default,
    matches every historical use) from service accounts (machine
    identities) and from the anonymous visitors of a published app
    (``public_app``) and guests (``guest``), built only by ``viewer_principal``.
    Callers that persist ``email`` / treat
    the identity as a real mailbox MUST gate on
    ``principal_kind == "user"`` — the synthetic email on a
    service-account AuthUser is clearly non-deliverable, but
    writing it to a grant/audit row would still corrupt the
    record with a non-real address.

    ``tenant_id`` is the principal's active tenant. Stays
    ``None`` until tenants are activated for a deployment so
    callers on a deployment without tenants enabled continue to
    see a single shared scope.

        Attributes:
            display_name (str):
            email (str):
            user_id (str):
            force_password_change (bool | Unset):  Default: False.
            granted_project_ids (list[UUID] | None | Unset):
            granted_scopes (list[str] | None | Unset):
            is_admin (bool | Unset):  Default: False.
            organization_origin (None | str | Unset):
            organizations (AuthUserOrganizations | Unset):
            principal_kind (AuthUserPrincipalKind | Unset):  Default: AuthUserPrincipalKind.USER.
            tenant_id (None | Unset | UUID):
    """

    display_name: str
    email: str
    user_id: str
    force_password_change: bool | Unset = False
    granted_project_ids: list[UUID] | None | Unset = UNSET
    granted_scopes: list[str] | None | Unset = UNSET
    is_admin: bool | Unset = False
    organization_origin: None | str | Unset = UNSET
    organizations: AuthUserOrganizations | Unset = UNSET
    principal_kind: AuthUserPrincipalKind | Unset = AuthUserPrincipalKind.USER
    tenant_id: None | Unset | UUID = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        display_name = self.display_name

        email = self.email

        user_id = self.user_id

        force_password_change = self.force_password_change

        granted_project_ids: list[str] | None | Unset
        if isinstance(self.granted_project_ids, Unset):
            granted_project_ids = UNSET
        elif isinstance(self.granted_project_ids, list):
            granted_project_ids = []
            for granted_project_ids_type_0_item_data in self.granted_project_ids:
                granted_project_ids_type_0_item = str(granted_project_ids_type_0_item_data)
                granted_project_ids.append(granted_project_ids_type_0_item)

        else:
            granted_project_ids = self.granted_project_ids

        granted_scopes: list[str] | None | Unset
        if isinstance(self.granted_scopes, Unset):
            granted_scopes = UNSET
        elif isinstance(self.granted_scopes, list):
            granted_scopes = self.granted_scopes

        else:
            granted_scopes = self.granted_scopes

        is_admin = self.is_admin

        organization_origin: None | str | Unset
        if isinstance(self.organization_origin, Unset):
            organization_origin = UNSET
        else:
            organization_origin = self.organization_origin

        organizations: dict[str, Any] | Unset = UNSET
        if not isinstance(self.organizations, Unset):
            organizations = self.organizations.to_dict()

        principal_kind: str | Unset = UNSET
        if not isinstance(self.principal_kind, Unset):
            principal_kind = self.principal_kind.value

        tenant_id: None | str | Unset
        if isinstance(self.tenant_id, Unset):
            tenant_id = UNSET
        elif isinstance(self.tenant_id, UUID):
            tenant_id = str(self.tenant_id)
        else:
            tenant_id = self.tenant_id

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "display_name": display_name,
                "email": email,
                "user_id": user_id,
            }
        )
        if force_password_change is not UNSET:
            field_dict["force_password_change"] = force_password_change
        if granted_project_ids is not UNSET:
            field_dict["granted_project_ids"] = granted_project_ids
        if granted_scopes is not UNSET:
            field_dict["granted_scopes"] = granted_scopes
        if is_admin is not UNSET:
            field_dict["is_admin"] = is_admin
        if organization_origin is not UNSET:
            field_dict["organization_origin"] = organization_origin
        if organizations is not UNSET:
            field_dict["organizations"] = organizations
        if principal_kind is not UNSET:
            field_dict["principal_kind"] = principal_kind
        if tenant_id is not UNSET:
            field_dict["tenant_id"] = tenant_id

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.auth_user_organizations import AuthUserOrganizations  # noqa: PLC0415

        d = dict(src_dict)
        display_name = d.pop("display_name")

        email = d.pop("email")

        user_id = d.pop("user_id")

        force_password_change = d.pop("force_password_change", UNSET)

        def _parse_granted_project_ids(data: object) -> list[UUID] | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, list):
                    raise TypeError()
                granted_project_ids_type_0 = []
                _granted_project_ids_type_0 = data
                for granted_project_ids_type_0_item_data in _granted_project_ids_type_0:
                    granted_project_ids_type_0_item = UUID(granted_project_ids_type_0_item_data)

                    granted_project_ids_type_0.append(granted_project_ids_type_0_item)

                return granted_project_ids_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[UUID] | None | Unset, data)

        granted_project_ids = _parse_granted_project_ids(d.pop("granted_project_ids", UNSET))

        def _parse_granted_scopes(data: object) -> list[str] | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, list):
                    raise TypeError()
                granted_scopes_type_0 = cast(list[str], data)

                return granted_scopes_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[str] | None | Unset, data)

        granted_scopes = _parse_granted_scopes(d.pop("granted_scopes", UNSET))

        is_admin = d.pop("is_admin", UNSET)

        def _parse_organization_origin(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        organization_origin = _parse_organization_origin(d.pop("organization_origin", UNSET))

        _organizations = d.pop("organizations", UNSET)
        organizations: AuthUserOrganizations | Unset
        if isinstance(_organizations, Unset):
            organizations = UNSET
        else:
            organizations = AuthUserOrganizations.from_dict(_organizations)

        _principal_kind = d.pop("principal_kind", UNSET)
        principal_kind: AuthUserPrincipalKind | Unset
        if isinstance(_principal_kind, Unset):
            principal_kind = UNSET
        else:
            principal_kind = AuthUserPrincipalKind(_principal_kind)

        def _parse_tenant_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                tenant_id_type_0 = UUID(data)

                return tenant_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        tenant_id = _parse_tenant_id(d.pop("tenant_id", UNSET))

        auth_user = cls(
            display_name=display_name,
            email=email,
            user_id=user_id,
            force_password_change=force_password_change,
            granted_project_ids=granted_project_ids,
            granted_scopes=granted_scopes,
            is_admin=is_admin,
            organization_origin=organization_origin,
            organizations=organizations,
            principal_kind=principal_kind,
            tenant_id=tenant_id,
        )

        auth_user.additional_properties = d
        return auth_user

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
