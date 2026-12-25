from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.entity_resolution_run_read_counts import EntityResolutionRunReadCounts
    from ..models.entity_resolution_run_read_metadata_json import EntityResolutionRunReadMetadataJson
    from ..models.entity_resolution_run_read_progress import EntityResolutionRunReadProgress


T = TypeVar("T", bound="EntityResolutionRunRead")


@_attrs_define
class EntityResolutionRunRead:
    """
    Attributes:
        completed_at (datetime.datetime | None):
        contract_id (UUID):
        contract_version (int):
        counts (EntityResolutionRunReadCounts):
        created_at (datetime.datetime):
        created_by (None | UUID):
        engine (str):
        entity_type_name (str):
        error_text (None | str):
        execution_state (str):
        id (UUID):
        metadata_json (EntityResolutionRunReadMetadataJson):
        progress (EntityResolutionRunReadProgress):
        project_id (UUID):
        started_at (datetime.datetime | None):
        status (str):
        tenant_id (None | UUID):
        updated_at (datetime.datetime):
        warnings (list[str] | Unset): Conditions that limit what this run could find: a blocked activation gate (no
            merges applied), entities the embedding frontier never compared, and composite keys that match only within one
            source while the entity type spans several.
    """

    completed_at: datetime.datetime | None
    contract_id: UUID
    contract_version: int
    counts: EntityResolutionRunReadCounts
    created_at: datetime.datetime
    created_by: None | UUID
    engine: str
    entity_type_name: str
    error_text: None | str
    execution_state: str
    id: UUID
    metadata_json: EntityResolutionRunReadMetadataJson
    progress: EntityResolutionRunReadProgress
    project_id: UUID
    started_at: datetime.datetime | None
    status: str
    tenant_id: None | UUID
    updated_at: datetime.datetime
    warnings: list[str] | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        completed_at: None | str
        if isinstance(self.completed_at, datetime.datetime):
            completed_at = self.completed_at.isoformat()
        else:
            completed_at = self.completed_at

        contract_id = str(self.contract_id)

        contract_version = self.contract_version

        counts = self.counts.to_dict()

        created_at = self.created_at.isoformat()

        created_by: None | str
        if isinstance(self.created_by, UUID):
            created_by = str(self.created_by)
        else:
            created_by = self.created_by

        engine = self.engine

        entity_type_name = self.entity_type_name

        error_text: None | str
        error_text = self.error_text

        execution_state = self.execution_state

        id = str(self.id)

        metadata_json = self.metadata_json.to_dict()

        progress = self.progress.to_dict()

        project_id = str(self.project_id)

        started_at: None | str
        if isinstance(self.started_at, datetime.datetime):
            started_at = self.started_at.isoformat()
        else:
            started_at = self.started_at

        status = self.status

        tenant_id: None | str
        if isinstance(self.tenant_id, UUID):
            tenant_id = str(self.tenant_id)
        else:
            tenant_id = self.tenant_id

        updated_at = self.updated_at.isoformat()

        warnings: list[str] | Unset = UNSET
        if not isinstance(self.warnings, Unset):
            warnings = self.warnings

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "completed_at": completed_at,
                "contract_id": contract_id,
                "contract_version": contract_version,
                "counts": counts,
                "created_at": created_at,
                "created_by": created_by,
                "engine": engine,
                "entity_type_name": entity_type_name,
                "error_text": error_text,
                "execution_state": execution_state,
                "id": id,
                "metadata_json": metadata_json,
                "progress": progress,
                "project_id": project_id,
                "started_at": started_at,
                "status": status,
                "tenant_id": tenant_id,
                "updated_at": updated_at,
            }
        )
        if warnings is not UNSET:
            field_dict["warnings"] = warnings

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.entity_resolution_run_read_counts import EntityResolutionRunReadCounts  # noqa: PLC0415
        from ..models.entity_resolution_run_read_metadata_json import EntityResolutionRunReadMetadataJson  # noqa: PLC0415
        from ..models.entity_resolution_run_read_progress import EntityResolutionRunReadProgress  # noqa: PLC0415

        d = dict(src_dict)

        def _parse_completed_at(data: object) -> datetime.datetime | None:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                completed_at_type_0 = datetime.datetime.fromisoformat(data)

                return completed_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None, data)

        completed_at = _parse_completed_at(d.pop("completed_at"))

        contract_id = UUID(d.pop("contract_id"))

        contract_version = d.pop("contract_version")

        counts = EntityResolutionRunReadCounts.from_dict(d.pop("counts"))

        created_at = datetime.datetime.fromisoformat(d.pop("created_at"))

        def _parse_created_by(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                created_by_type_0 = UUID(data)

                return created_by_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        created_by = _parse_created_by(d.pop("created_by"))

        engine = d.pop("engine")

        entity_type_name = d.pop("entity_type_name")

        def _parse_error_text(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        error_text = _parse_error_text(d.pop("error_text"))

        execution_state = d.pop("execution_state")

        id = UUID(d.pop("id"))

        metadata_json = EntityResolutionRunReadMetadataJson.from_dict(d.pop("metadata_json"))

        progress = EntityResolutionRunReadProgress.from_dict(d.pop("progress"))

        project_id = UUID(d.pop("project_id"))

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

        def _parse_tenant_id(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                tenant_id_type_0 = UUID(data)

                return tenant_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        tenant_id = _parse_tenant_id(d.pop("tenant_id"))

        updated_at = datetime.datetime.fromisoformat(d.pop("updated_at"))

        warnings = cast(list[str], d.pop("warnings", UNSET))

        entity_resolution_run_read = cls(
            completed_at=completed_at,
            contract_id=contract_id,
            contract_version=contract_version,
            counts=counts,
            created_at=created_at,
            created_by=created_by,
            engine=engine,
            entity_type_name=entity_type_name,
            error_text=error_text,
            execution_state=execution_state,
            id=id,
            metadata_json=metadata_json,
            progress=progress,
            project_id=project_id,
            started_at=started_at,
            status=status,
            tenant_id=tenant_id,
            updated_at=updated_at,
            warnings=warnings,
        )

        entity_resolution_run_read.additional_properties = d
        return entity_resolution_run_read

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
