from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

T = TypeVar("T", bound="TenantCustomDomainRead")


@_attrs_define
class TenantCustomDomainRead:
    """
    Attributes:
        created_at (datetime.datetime):
        domain (str):
        id (UUID):
        last_checked_at (datetime.datetime | None):
        last_error (None | str):
        tenant_id (UUID):
        updated_at (datetime.datetime):
        use_for_links (bool):
        verification_status (str):
        verification_token (str):
        verified_at (datetime.datetime | None):
        routing_target (None | str | Unset):
        verification_record_name (str | Unset):  Default: ''.
    """

    created_at: datetime.datetime
    domain: str
    id: UUID
    last_checked_at: datetime.datetime | None
    last_error: None | str
    tenant_id: UUID
    updated_at: datetime.datetime
    use_for_links: bool
    verification_status: str
    verification_token: str
    verified_at: datetime.datetime | None
    routing_target: None | str | Unset = UNSET
    verification_record_name: str | Unset = ""
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        created_at = self.created_at.isoformat()

        domain = self.domain

        id = str(self.id)

        last_checked_at: None | str
        if isinstance(self.last_checked_at, datetime.datetime):
            last_checked_at = self.last_checked_at.isoformat()
        else:
            last_checked_at = self.last_checked_at

        last_error: None | str
        last_error = self.last_error

        tenant_id = str(self.tenant_id)

        updated_at = self.updated_at.isoformat()

        use_for_links = self.use_for_links

        verification_status = self.verification_status

        verification_token = self.verification_token

        verified_at: None | str
        if isinstance(self.verified_at, datetime.datetime):
            verified_at = self.verified_at.isoformat()
        else:
            verified_at = self.verified_at

        routing_target: None | str | Unset
        if isinstance(self.routing_target, Unset):
            routing_target = UNSET
        else:
            routing_target = self.routing_target

        verification_record_name = self.verification_record_name

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "created_at": created_at,
                "domain": domain,
                "id": id,
                "last_checked_at": last_checked_at,
                "last_error": last_error,
                "tenant_id": tenant_id,
                "updated_at": updated_at,
                "use_for_links": use_for_links,
                "verification_status": verification_status,
                "verification_token": verification_token,
                "verified_at": verified_at,
            }
        )
        if routing_target is not UNSET:
            field_dict["routing_target"] = routing_target
        if verification_record_name is not UNSET:
            field_dict["verification_record_name"] = verification_record_name

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        created_at = datetime.datetime.fromisoformat(d.pop("created_at"))

        domain = d.pop("domain")

        id = UUID(d.pop("id"))

        def _parse_last_checked_at(data: object) -> datetime.datetime | None:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                last_checked_at_type_0 = datetime.datetime.fromisoformat(data)

                return last_checked_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None, data)

        last_checked_at = _parse_last_checked_at(d.pop("last_checked_at"))

        def _parse_last_error(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        last_error = _parse_last_error(d.pop("last_error"))

        tenant_id = UUID(d.pop("tenant_id"))

        updated_at = datetime.datetime.fromisoformat(d.pop("updated_at"))

        use_for_links = d.pop("use_for_links")

        verification_status = d.pop("verification_status")

        verification_token = d.pop("verification_token")

        def _parse_verified_at(data: object) -> datetime.datetime | None:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                verified_at_type_0 = datetime.datetime.fromisoformat(data)

                return verified_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None, data)

        verified_at = _parse_verified_at(d.pop("verified_at"))

        def _parse_routing_target(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        routing_target = _parse_routing_target(d.pop("routing_target", UNSET))

        verification_record_name = d.pop("verification_record_name", UNSET)

        tenant_custom_domain_read = cls(
            created_at=created_at,
            domain=domain,
            id=id,
            last_checked_at=last_checked_at,
            last_error=last_error,
            tenant_id=tenant_id,
            updated_at=updated_at,
            use_for_links=use_for_links,
            verification_status=verification_status,
            verification_token=verification_token,
            verified_at=verified_at,
            routing_target=routing_target,
            verification_record_name=verification_record_name,
        )

        tenant_custom_domain_read.additional_properties = d
        return tenant_custom_domain_read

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
