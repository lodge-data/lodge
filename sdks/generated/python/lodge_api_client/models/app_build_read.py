from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

T = TypeVar("T", bound="AppBuildRead")


@_attrs_define
class AppBuildRead:
    """
    Attributes:
        job_id (UUID):
        message (str):
        phase (str):
        revision (int):
        status (str):
        workspace_id (UUID):
        error (None | str | Unset):
        warnings (list[str] | Unset):
    """

    job_id: UUID
    message: str
    phase: str
    revision: int
    status: str
    workspace_id: UUID
    error: None | str | Unset = UNSET
    warnings: list[str] | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        job_id = str(self.job_id)

        message = self.message

        phase = self.phase

        revision = self.revision

        status = self.status

        workspace_id = str(self.workspace_id)

        error: None | str | Unset
        if isinstance(self.error, Unset):
            error = UNSET
        else:
            error = self.error

        warnings: list[str] | Unset = UNSET
        if not isinstance(self.warnings, Unset):
            warnings = self.warnings

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "job_id": job_id,
                "message": message,
                "phase": phase,
                "revision": revision,
                "status": status,
                "workspace_id": workspace_id,
            }
        )
        if error is not UNSET:
            field_dict["error"] = error
        if warnings is not UNSET:
            field_dict["warnings"] = warnings

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        job_id = UUID(d.pop("job_id"))

        message = d.pop("message")

        phase = d.pop("phase")

        revision = d.pop("revision")

        status = d.pop("status")

        workspace_id = UUID(d.pop("workspace_id"))

        def _parse_error(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        error = _parse_error(d.pop("error", UNSET))

        warnings = cast(list[str], d.pop("warnings", UNSET))

        app_build_read = cls(
            job_id=job_id,
            message=message,
            phase=phase,
            revision=revision,
            status=status,
            workspace_id=workspace_id,
            error=error,
            warnings=warnings,
        )

        app_build_read.additional_properties = d
        return app_build_read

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
