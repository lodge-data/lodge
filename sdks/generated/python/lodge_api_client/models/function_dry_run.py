from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

if TYPE_CHECKING:
    from ..models.function_dry_run_manifest import FunctionDryRunManifest


T = TypeVar("T", bound="FunctionDryRun")


@_attrs_define
class FunctionDryRun:
    """
    Attributes:
        dry_run (bool): Always true.
        function_id (UUID):
        manifest (FunctionDryRunManifest): The manifest the sandboxed run produced, otherwise unchanged.
        materialized (bool): Always false: a dry run writes nothing.
    """

    dry_run: bool
    function_id: UUID
    manifest: FunctionDryRunManifest
    materialized: bool
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        dry_run = self.dry_run

        function_id = str(self.function_id)

        manifest = self.manifest.to_dict()

        materialized = self.materialized

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "dry_run": dry_run,
                "function_id": function_id,
                "manifest": manifest,
                "materialized": materialized,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.function_dry_run_manifest import FunctionDryRunManifest  # noqa: PLC0415

        d = dict(src_dict)
        dry_run = d.pop("dry_run")

        function_id = UUID(d.pop("function_id"))

        manifest = FunctionDryRunManifest.from_dict(d.pop("manifest"))

        materialized = d.pop("materialized")

        function_dry_run = cls(
            dry_run=dry_run,
            function_id=function_id,
            manifest=manifest,
            materialized=materialized,
        )

        function_dry_run.additional_properties = d
        return function_dry_run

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
