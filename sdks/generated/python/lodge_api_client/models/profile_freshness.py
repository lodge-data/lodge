from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

T = TypeVar("T", bound="ProfileFreshness")


@_attrs_define
class ProfileFreshness:
    """
    Attributes:
        last_source_at (datetime.datetime | None | Unset):
        materialized_at (datetime.datetime | None | Unset):
        source_fingerprint (None | str | Unset):
        status (None | str | Unset): "fresh", "stale", or "missing".
    """

    last_source_at: datetime.datetime | None | Unset = UNSET
    materialized_at: datetime.datetime | None | Unset = UNSET
    source_fingerprint: None | str | Unset = UNSET
    status: None | str | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        last_source_at: None | str | Unset
        if isinstance(self.last_source_at, Unset):
            last_source_at = UNSET
        elif isinstance(self.last_source_at, datetime.datetime):
            last_source_at = self.last_source_at.isoformat()
        else:
            last_source_at = self.last_source_at

        materialized_at: None | str | Unset
        if isinstance(self.materialized_at, Unset):
            materialized_at = UNSET
        elif isinstance(self.materialized_at, datetime.datetime):
            materialized_at = self.materialized_at.isoformat()
        else:
            materialized_at = self.materialized_at

        source_fingerprint: None | str | Unset
        if isinstance(self.source_fingerprint, Unset):
            source_fingerprint = UNSET
        else:
            source_fingerprint = self.source_fingerprint

        status: None | str | Unset
        if isinstance(self.status, Unset):
            status = UNSET
        else:
            status = self.status

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update({})
        if last_source_at is not UNSET:
            field_dict["last_source_at"] = last_source_at
        if materialized_at is not UNSET:
            field_dict["materialized_at"] = materialized_at
        if source_fingerprint is not UNSET:
            field_dict["source_fingerprint"] = source_fingerprint
        if status is not UNSET:
            field_dict["status"] = status

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)

        def _parse_last_source_at(data: object) -> datetime.datetime | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                last_source_at_type_0 = datetime.datetime.fromisoformat(data)

                return last_source_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None | Unset, data)

        last_source_at = _parse_last_source_at(d.pop("last_source_at", UNSET))

        def _parse_materialized_at(data: object) -> datetime.datetime | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                materialized_at_type_0 = datetime.datetime.fromisoformat(data)

                return materialized_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None | Unset, data)

        materialized_at = _parse_materialized_at(d.pop("materialized_at", UNSET))

        def _parse_source_fingerprint(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        source_fingerprint = _parse_source_fingerprint(d.pop("source_fingerprint", UNSET))

        def _parse_status(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        status = _parse_status(d.pop("status", UNSET))

        profile_freshness = cls(
            last_source_at=last_source_at,
            materialized_at=materialized_at,
            source_fingerprint=source_fingerprint,
            status=status,
        )

        profile_freshness.additional_properties = d
        return profile_freshness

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
