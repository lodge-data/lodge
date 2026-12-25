from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

if TYPE_CHECKING:
    from ..models.function_dry_run_manifest import FunctionDryRunManifest


T = TypeVar("T", bound="FunctionPreviewStatus")


@_attrs_define
class FunctionPreviewStatus:
    """
    Attributes:
        cancel_requested (bool):
        error (None | str):
        function_id (UUID):
        id (UUID):
        manifest (FunctionDryRunManifest | None):
        phase (str):
        status (str):
    """

    cancel_requested: bool
    error: None | str
    function_id: UUID
    id: UUID
    manifest: FunctionDryRunManifest | None
    phase: str
    status: str
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.function_dry_run_manifest import FunctionDryRunManifest  # noqa: PLC0415

        cancel_requested = self.cancel_requested

        error: None | str
        error = self.error

        function_id = str(self.function_id)

        id = str(self.id)

        manifest: dict[str, Any] | None
        if isinstance(self.manifest, FunctionDryRunManifest):
            manifest = self.manifest.to_dict()
        else:
            manifest = self.manifest

        phase = self.phase

        status = self.status

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "cancel_requested": cancel_requested,
                "error": error,
                "function_id": function_id,
                "id": id,
                "manifest": manifest,
                "phase": phase,
                "status": status,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.function_dry_run_manifest import FunctionDryRunManifest  # noqa: PLC0415

        d = dict(src_dict)
        cancel_requested = d.pop("cancel_requested")

        def _parse_error(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        error = _parse_error(d.pop("error"))

        function_id = UUID(d.pop("function_id"))

        id = UUID(d.pop("id"))

        def _parse_manifest(data: object) -> FunctionDryRunManifest | None:
            if data is None:
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                manifest_type_0 = FunctionDryRunManifest.from_dict(data)

                return manifest_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(FunctionDryRunManifest | None, data)

        manifest = _parse_manifest(d.pop("manifest"))

        phase = d.pop("phase")

        status = d.pop("status")

        function_preview_status = cls(
            cancel_requested=cancel_requested,
            error=error,
            function_id=function_id,
            id=id,
            manifest=manifest,
            phase=phase,
            status=status,
        )

        function_preview_status.additional_properties = d
        return function_preview_status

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
