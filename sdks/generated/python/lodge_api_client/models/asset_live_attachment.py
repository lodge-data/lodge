from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

T = TypeVar("T", bound="AssetLiveAttachment")


@_attrs_define
class AssetLiveAttachment:
    """Live stream process attached to this asset.

    The workspace view uses this to surface heavyweight live producers
    directly on asset rows. ``state`` is intentionally coarse:
    ``running`` means pausing cancels the active stream run; ``paused``
    means resuming starts the same stream trigger again.

        Attributes:
            attached_via (str):
            definition_id (UUID):
            pipeline_name (str):
            run_id (UUID):
            run_status (str):
            state (str):
            updated_at (datetime.datetime):
            trigger_id (None | Unset | UUID):
            trigger_key (None | str | Unset):
    """

    attached_via: str
    definition_id: UUID
    pipeline_name: str
    run_id: UUID
    run_status: str
    state: str
    updated_at: datetime.datetime
    trigger_id: None | Unset | UUID = UNSET
    trigger_key: None | str | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        attached_via = self.attached_via

        definition_id = str(self.definition_id)

        pipeline_name = self.pipeline_name

        run_id = str(self.run_id)

        run_status = self.run_status

        state = self.state

        updated_at = self.updated_at.isoformat()

        trigger_id: None | str | Unset
        if isinstance(self.trigger_id, Unset):
            trigger_id = UNSET
        elif isinstance(self.trigger_id, UUID):
            trigger_id = str(self.trigger_id)
        else:
            trigger_id = self.trigger_id

        trigger_key: None | str | Unset
        if isinstance(self.trigger_key, Unset):
            trigger_key = UNSET
        else:
            trigger_key = self.trigger_key

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "attached_via": attached_via,
                "definition_id": definition_id,
                "pipeline_name": pipeline_name,
                "run_id": run_id,
                "run_status": run_status,
                "state": state,
                "updated_at": updated_at,
            }
        )
        if trigger_id is not UNSET:
            field_dict["trigger_id"] = trigger_id
        if trigger_key is not UNSET:
            field_dict["trigger_key"] = trigger_key

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        attached_via = d.pop("attached_via")

        definition_id = UUID(d.pop("definition_id"))

        pipeline_name = d.pop("pipeline_name")

        run_id = UUID(d.pop("run_id"))

        run_status = d.pop("run_status")

        state = d.pop("state")

        updated_at = datetime.datetime.fromisoformat(d.pop("updated_at"))

        def _parse_trigger_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                trigger_id_type_0 = UUID(data)

                return trigger_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        trigger_id = _parse_trigger_id(d.pop("trigger_id", UNSET))

        def _parse_trigger_key(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        trigger_key = _parse_trigger_key(d.pop("trigger_key", UNSET))

        asset_live_attachment = cls(
            attached_via=attached_via,
            definition_id=definition_id,
            pipeline_name=pipeline_name,
            run_id=run_id,
            run_status=run_status,
            state=state,
            updated_at=updated_at,
            trigger_id=trigger_id,
            trigger_key=trigger_key,
        )

        asset_live_attachment.additional_properties = d
        return asset_live_attachment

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
