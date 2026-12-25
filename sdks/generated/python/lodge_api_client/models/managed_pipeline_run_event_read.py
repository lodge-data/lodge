from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

if TYPE_CHECKING:
    from ..models.managed_pipeline_run_event_read_payload import ManagedPipelineRunEventReadPayload


T = TypeVar("T", bound="ManagedPipelineRunEventRead")


@_attrs_define
class ManagedPipelineRunEventRead:
    """
    Attributes:
        emitted_at (datetime.datetime):
        id (UUID):
        kind (str):
        node_key (None | str):
        payload (ManagedPipelineRunEventReadPayload):
        project_id (UUID):
        run_id (UUID):
    """

    emitted_at: datetime.datetime
    id: UUID
    kind: str
    node_key: None | str
    payload: ManagedPipelineRunEventReadPayload
    project_id: UUID
    run_id: UUID
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        emitted_at = self.emitted_at.isoformat()

        id = str(self.id)

        kind = self.kind

        node_key: None | str
        node_key = self.node_key

        payload = self.payload.to_dict()

        project_id = str(self.project_id)

        run_id = str(self.run_id)

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "emitted_at": emitted_at,
                "id": id,
                "kind": kind,
                "node_key": node_key,
                "payload": payload,
                "project_id": project_id,
                "run_id": run_id,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.managed_pipeline_run_event_read_payload import ManagedPipelineRunEventReadPayload  # noqa: PLC0415

        d = dict(src_dict)
        emitted_at = datetime.datetime.fromisoformat(d.pop("emitted_at"))

        id = UUID(d.pop("id"))

        kind = d.pop("kind")

        def _parse_node_key(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        node_key = _parse_node_key(d.pop("node_key"))

        payload = ManagedPipelineRunEventReadPayload.from_dict(d.pop("payload"))

        project_id = UUID(d.pop("project_id"))

        run_id = UUID(d.pop("run_id"))

        managed_pipeline_run_event_read = cls(
            emitted_at=emitted_at,
            id=id,
            kind=kind,
            node_key=node_key,
            payload=payload,
            project_id=project_id,
            run_id=run_id,
        )

        managed_pipeline_run_event_read.additional_properties = d
        return managed_pipeline_run_event_read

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
