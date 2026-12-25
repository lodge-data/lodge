from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.entity_profile_batch_result_profile_type_0 import EntityProfileBatchResultProfileType0


T = TypeVar("T", bound="EntityProfileBatchResult")


@_attrs_define
class EntityProfileBatchResult:
    """
    Attributes:
        entity_id (UUID):
        ok (bool):
        status (int):
        error (None | str | Unset):
        profile (EntityProfileBatchResultProfileType0 | None | Unset):
    """

    entity_id: UUID
    ok: bool
    status: int
    error: None | str | Unset = UNSET
    profile: EntityProfileBatchResultProfileType0 | None | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.entity_profile_batch_result_profile_type_0 import EntityProfileBatchResultProfileType0  # noqa: PLC0415

        entity_id = str(self.entity_id)

        ok = self.ok

        status = self.status

        error: None | str | Unset
        if isinstance(self.error, Unset):
            error = UNSET
        else:
            error = self.error

        profile: dict[str, Any] | None | Unset
        if isinstance(self.profile, Unset):
            profile = UNSET
        elif isinstance(self.profile, EntityProfileBatchResultProfileType0):
            profile = self.profile.to_dict()
        else:
            profile = self.profile

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "entity_id": entity_id,
                "ok": ok,
                "status": status,
            }
        )
        if error is not UNSET:
            field_dict["error"] = error
        if profile is not UNSET:
            field_dict["profile"] = profile

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.entity_profile_batch_result_profile_type_0 import EntityProfileBatchResultProfileType0  # noqa: PLC0415

        d = dict(src_dict)
        entity_id = UUID(d.pop("entity_id"))

        ok = d.pop("ok")

        status = d.pop("status")

        def _parse_error(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        error = _parse_error(d.pop("error", UNSET))

        def _parse_profile(data: object) -> EntityProfileBatchResultProfileType0 | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                profile_type_0 = EntityProfileBatchResultProfileType0.from_dict(data)

                return profile_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(EntityProfileBatchResultProfileType0 | None | Unset, data)

        profile = _parse_profile(d.pop("profile", UNSET))

        entity_profile_batch_result = cls(
            entity_id=entity_id,
            ok=ok,
            status=status,
            error=error,
            profile=profile,
        )

        entity_profile_batch_result.additional_properties = d
        return entity_profile_batch_result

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
