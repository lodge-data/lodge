from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

T = TypeVar("T", bound="AccessChangeApplyingJob")


@_attrs_define
class AccessChangeApplyingJob:
    """Work the approval started, with its progress.

    Attributes:
        job_id (UUID):
        kind (str):
        mapping_name (None | str):
        processed (int):
        rule_name (None | str):
        source_kind (None | str):
        started_at (datetime.datetime | None):
        status (str):
        total (int | None):
    """

    job_id: UUID
    kind: str
    mapping_name: None | str
    processed: int
    rule_name: None | str
    source_kind: None | str
    started_at: datetime.datetime | None
    status: str
    total: int | None
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        job_id = str(self.job_id)

        kind = self.kind

        mapping_name: None | str
        mapping_name = self.mapping_name

        processed = self.processed

        rule_name: None | str
        rule_name = self.rule_name

        source_kind: None | str
        source_kind = self.source_kind

        started_at: None | str
        if isinstance(self.started_at, datetime.datetime):
            started_at = self.started_at.isoformat()
        else:
            started_at = self.started_at

        status = self.status

        total: int | None
        total = self.total

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "job_id": job_id,
                "kind": kind,
                "mapping_name": mapping_name,
                "processed": processed,
                "rule_name": rule_name,
                "source_kind": source_kind,
                "started_at": started_at,
                "status": status,
                "total": total,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        job_id = UUID(d.pop("job_id"))

        kind = d.pop("kind")

        def _parse_mapping_name(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        mapping_name = _parse_mapping_name(d.pop("mapping_name"))

        processed = d.pop("processed")

        def _parse_rule_name(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        rule_name = _parse_rule_name(d.pop("rule_name"))

        def _parse_source_kind(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        source_kind = _parse_source_kind(d.pop("source_kind"))

        def _parse_started_at(data: object) -> datetime.datetime | None:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                started_at_type_0 = datetime.datetime.fromisoformat(data)

                return started_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None, data)

        started_at = _parse_started_at(d.pop("started_at"))

        status = d.pop("status")

        def _parse_total(data: object) -> int | None:
            if data is None:
                return data
            return cast(int | None, data)

        total = _parse_total(d.pop("total"))

        access_change_applying_job = cls(
            job_id=job_id,
            kind=kind,
            mapping_name=mapping_name,
            processed=processed,
            rule_name=rule_name,
            source_kind=source_kind,
            started_at=started_at,
            status=status,
            total=total,
        )

        access_change_applying_job.additional_properties = d
        return access_change_applying_job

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
