from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.tabular_ontology_mapping_read_latest_purge_run_type_0 import (
        TabularOntologyMappingReadLatestPurgeRunType0,
    )
    from ..models.tabular_ontology_mapping_read_mapping_config import TabularOntologyMappingReadMappingConfig
    from ..models.tabular_ontology_mapping_read_source_writeback import TabularOntologyMappingReadSourceWriteback
    from ..models.tabular_ontology_projector_status_read import TabularOntologyProjectorStatusRead


T = TypeVar("T", bound="TabularOntologyMappingRead")


@_attrs_define
class TabularOntologyMappingRead:
    """
    Attributes:
        approved_at (datetime.datetime):
        approved_by (None | UUID):
        created_at (datetime.datetime):
        datatable_id (UUID):
        id (UUID):
        mapping_config (TabularOntologyMappingReadMappingConfig):
        name (str):
        project_id (UUID):
        proposal_id (None | UUID):
        schema_fingerprint (str):
        status (str):
        updated_at (datetime.datetime):
        version (int):
        automatic_refresh_paused_at (datetime.datetime | None | Unset):
        automatic_refresh_paused_by (None | Unset | UUID):
        latest_purge_run (None | TabularOntologyMappingReadLatestPurgeRunType0 | Unset):
        projector_status (None | TabularOntologyProjectorStatusRead | Unset):
        source_writeback (TabularOntologyMappingReadSourceWriteback | Unset):
    """

    approved_at: datetime.datetime
    approved_by: None | UUID
    created_at: datetime.datetime
    datatable_id: UUID
    id: UUID
    mapping_config: TabularOntologyMappingReadMappingConfig
    name: str
    project_id: UUID
    proposal_id: None | UUID
    schema_fingerprint: str
    status: str
    updated_at: datetime.datetime
    version: int
    automatic_refresh_paused_at: datetime.datetime | None | Unset = UNSET
    automatic_refresh_paused_by: None | Unset | UUID = UNSET
    latest_purge_run: None | TabularOntologyMappingReadLatestPurgeRunType0 | Unset = UNSET
    projector_status: None | TabularOntologyProjectorStatusRead | Unset = UNSET
    source_writeback: TabularOntologyMappingReadSourceWriteback | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.tabular_ontology_mapping_read_latest_purge_run_type_0 import (
            TabularOntologyMappingReadLatestPurgeRunType0,  # noqa: PLC0415
        )
        from ..models.tabular_ontology_projector_status_read import TabularOntologyProjectorStatusRead  # noqa: PLC0415

        approved_at = self.approved_at.isoformat()

        approved_by: None | str
        if isinstance(self.approved_by, UUID):
            approved_by = str(self.approved_by)
        else:
            approved_by = self.approved_by

        created_at = self.created_at.isoformat()

        datatable_id = str(self.datatable_id)

        id = str(self.id)

        mapping_config = self.mapping_config.to_dict()

        name = self.name

        project_id = str(self.project_id)

        proposal_id: None | str
        if isinstance(self.proposal_id, UUID):
            proposal_id = str(self.proposal_id)
        else:
            proposal_id = self.proposal_id

        schema_fingerprint = self.schema_fingerprint

        status = self.status

        updated_at = self.updated_at.isoformat()

        version = self.version

        automatic_refresh_paused_at: None | str | Unset
        if isinstance(self.automatic_refresh_paused_at, Unset):
            automatic_refresh_paused_at = UNSET
        elif isinstance(self.automatic_refresh_paused_at, datetime.datetime):
            automatic_refresh_paused_at = self.automatic_refresh_paused_at.isoformat()
        else:
            automatic_refresh_paused_at = self.automatic_refresh_paused_at

        automatic_refresh_paused_by: None | str | Unset
        if isinstance(self.automatic_refresh_paused_by, Unset):
            automatic_refresh_paused_by = UNSET
        elif isinstance(self.automatic_refresh_paused_by, UUID):
            automatic_refresh_paused_by = str(self.automatic_refresh_paused_by)
        else:
            automatic_refresh_paused_by = self.automatic_refresh_paused_by

        latest_purge_run: dict[str, Any] | None | Unset
        if isinstance(self.latest_purge_run, Unset):
            latest_purge_run = UNSET
        elif isinstance(self.latest_purge_run, TabularOntologyMappingReadLatestPurgeRunType0):
            latest_purge_run = self.latest_purge_run.to_dict()
        else:
            latest_purge_run = self.latest_purge_run

        projector_status: dict[str, Any] | None | Unset
        if isinstance(self.projector_status, Unset):
            projector_status = UNSET
        elif isinstance(self.projector_status, TabularOntologyProjectorStatusRead):
            projector_status = self.projector_status.to_dict()
        else:
            projector_status = self.projector_status

        source_writeback: dict[str, Any] | Unset = UNSET
        if not isinstance(self.source_writeback, Unset):
            source_writeback = self.source_writeback.to_dict()

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "approved_at": approved_at,
                "approved_by": approved_by,
                "created_at": created_at,
                "datatable_id": datatable_id,
                "id": id,
                "mapping_config": mapping_config,
                "name": name,
                "project_id": project_id,
                "proposal_id": proposal_id,
                "schema_fingerprint": schema_fingerprint,
                "status": status,
                "updated_at": updated_at,
                "version": version,
            }
        )
        if automatic_refresh_paused_at is not UNSET:
            field_dict["automatic_refresh_paused_at"] = automatic_refresh_paused_at
        if automatic_refresh_paused_by is not UNSET:
            field_dict["automatic_refresh_paused_by"] = automatic_refresh_paused_by
        if latest_purge_run is not UNSET:
            field_dict["latest_purge_run"] = latest_purge_run
        if projector_status is not UNSET:
            field_dict["projector_status"] = projector_status
        if source_writeback is not UNSET:
            field_dict["source_writeback"] = source_writeback

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.tabular_ontology_mapping_read_latest_purge_run_type_0 import (
            TabularOntologyMappingReadLatestPurgeRunType0,  # noqa: PLC0415
        )
        from ..models.tabular_ontology_mapping_read_mapping_config import TabularOntologyMappingReadMappingConfig  # noqa: PLC0415
        from ..models.tabular_ontology_mapping_read_source_writeback import TabularOntologyMappingReadSourceWriteback  # noqa: PLC0415
        from ..models.tabular_ontology_projector_status_read import TabularOntologyProjectorStatusRead  # noqa: PLC0415

        d = dict(src_dict)
        approved_at = datetime.datetime.fromisoformat(d.pop("approved_at"))

        def _parse_approved_by(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                approved_by_type_0 = UUID(data)

                return approved_by_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        approved_by = _parse_approved_by(d.pop("approved_by"))

        created_at = datetime.datetime.fromisoformat(d.pop("created_at"))

        datatable_id = UUID(d.pop("datatable_id"))

        id = UUID(d.pop("id"))

        mapping_config = TabularOntologyMappingReadMappingConfig.from_dict(d.pop("mapping_config"))

        name = d.pop("name")

        project_id = UUID(d.pop("project_id"))

        def _parse_proposal_id(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                proposal_id_type_0 = UUID(data)

                return proposal_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        proposal_id = _parse_proposal_id(d.pop("proposal_id"))

        schema_fingerprint = d.pop("schema_fingerprint")

        status = d.pop("status")

        updated_at = datetime.datetime.fromisoformat(d.pop("updated_at"))

        version = d.pop("version")

        def _parse_automatic_refresh_paused_at(data: object) -> datetime.datetime | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                automatic_refresh_paused_at_type_0 = datetime.datetime.fromisoformat(data)

                return automatic_refresh_paused_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None | Unset, data)

        automatic_refresh_paused_at = _parse_automatic_refresh_paused_at(d.pop("automatic_refresh_paused_at", UNSET))

        def _parse_automatic_refresh_paused_by(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                automatic_refresh_paused_by_type_0 = UUID(data)

                return automatic_refresh_paused_by_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        automatic_refresh_paused_by = _parse_automatic_refresh_paused_by(d.pop("automatic_refresh_paused_by", UNSET))

        def _parse_latest_purge_run(data: object) -> None | TabularOntologyMappingReadLatestPurgeRunType0 | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                latest_purge_run_type_0 = TabularOntologyMappingReadLatestPurgeRunType0.from_dict(data)

                return latest_purge_run_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | TabularOntologyMappingReadLatestPurgeRunType0 | Unset, data)

        latest_purge_run = _parse_latest_purge_run(d.pop("latest_purge_run", UNSET))

        def _parse_projector_status(data: object) -> None | TabularOntologyProjectorStatusRead | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                projector_status_type_0 = TabularOntologyProjectorStatusRead.from_dict(data)

                return projector_status_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | TabularOntologyProjectorStatusRead | Unset, data)

        projector_status = _parse_projector_status(d.pop("projector_status", UNSET))

        _source_writeback = d.pop("source_writeback", UNSET)
        source_writeback: TabularOntologyMappingReadSourceWriteback | Unset
        if isinstance(_source_writeback, Unset):
            source_writeback = UNSET
        else:
            source_writeback = TabularOntologyMappingReadSourceWriteback.from_dict(_source_writeback)

        tabular_ontology_mapping_read = cls(
            approved_at=approved_at,
            approved_by=approved_by,
            created_at=created_at,
            datatable_id=datatable_id,
            id=id,
            mapping_config=mapping_config,
            name=name,
            project_id=project_id,
            proposal_id=proposal_id,
            schema_fingerprint=schema_fingerprint,
            status=status,
            updated_at=updated_at,
            version=version,
            automatic_refresh_paused_at=automatic_refresh_paused_at,
            automatic_refresh_paused_by=automatic_refresh_paused_by,
            latest_purge_run=latest_purge_run,
            projector_status=projector_status,
            source_writeback=source_writeback,
        )

        tabular_ontology_mapping_read.additional_properties = d
        return tabular_ontology_mapping_read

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
