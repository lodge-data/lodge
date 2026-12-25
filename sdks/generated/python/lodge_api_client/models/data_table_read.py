from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.data_table_read_columns_item import DataTableReadColumnsItem
    from ..models.data_table_read_expected_schema_type_0_item import DataTableReadExpectedSchemaType0Item
    from ..models.data_table_read_iceberg_maintenance_type_0 import DataTableReadIcebergMaintenanceType0
    from ..models.data_table_read_schema_overrides_type_0 import DataTableReadSchemaOverridesType0


T = TypeVar("T", bound="DataTableRead")


@_attrs_define
class DataTableRead:
    """
    Attributes:
        columns (list[DataTableReadColumnsItem]):
        display_name (str):
        id (UUID):
        project_id (UUID):
        source_filename (str):
        status (str):
        archived_at (datetime.datetime | None | Unset):
        archived_parquet_key (None | str | Unset):
        column_count (int | None | Unset):
        connector_config_id (None | Unset | UUID):
        content_hash (None | str | Unset):
        document_id (None | Unset | UUID):
        expected_schema (list[DataTableReadExpectedSchemaType0Item] | None | Unset):
        iceberg_maintenance (DataTableReadIcebergMaintenanceType0 | None | Unset):
        live_transaction_id (None | Unset | UUID):
        project_branch_id (None | Unset | UUID):
        row_count (int | None | Unset):
        schema_overrides (DataTableReadSchemaOverridesType0 | None | Unset):
        source_path (None | str | Unset):
        storage_format (str | Unset):  Default: 'native'.
    """

    columns: list[DataTableReadColumnsItem]
    display_name: str
    id: UUID
    project_id: UUID
    source_filename: str
    status: str
    archived_at: datetime.datetime | None | Unset = UNSET
    archived_parquet_key: None | str | Unset = UNSET
    column_count: int | None | Unset = UNSET
    connector_config_id: None | Unset | UUID = UNSET
    content_hash: None | str | Unset = UNSET
    document_id: None | Unset | UUID = UNSET
    expected_schema: list[DataTableReadExpectedSchemaType0Item] | None | Unset = UNSET
    iceberg_maintenance: DataTableReadIcebergMaintenanceType0 | None | Unset = UNSET
    live_transaction_id: None | Unset | UUID = UNSET
    project_branch_id: None | Unset | UUID = UNSET
    row_count: int | None | Unset = UNSET
    schema_overrides: DataTableReadSchemaOverridesType0 | None | Unset = UNSET
    source_path: None | str | Unset = UNSET
    storage_format: str | Unset = "native"
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.data_table_read_iceberg_maintenance_type_0 import DataTableReadIcebergMaintenanceType0  # noqa: PLC0415
        from ..models.data_table_read_schema_overrides_type_0 import DataTableReadSchemaOverridesType0  # noqa: PLC0415

        columns = []
        for columns_item_data in self.columns:
            columns_item = columns_item_data.to_dict()
            columns.append(columns_item)

        display_name = self.display_name

        id = str(self.id)

        project_id = str(self.project_id)

        source_filename = self.source_filename

        status = self.status

        archived_at: None | str | Unset
        if isinstance(self.archived_at, Unset):
            archived_at = UNSET
        elif isinstance(self.archived_at, datetime.datetime):
            archived_at = self.archived_at.isoformat()
        else:
            archived_at = self.archived_at

        archived_parquet_key: None | str | Unset
        if isinstance(self.archived_parquet_key, Unset):
            archived_parquet_key = UNSET
        else:
            archived_parquet_key = self.archived_parquet_key

        column_count: int | None | Unset
        if isinstance(self.column_count, Unset):
            column_count = UNSET
        else:
            column_count = self.column_count

        connector_config_id: None | str | Unset
        if isinstance(self.connector_config_id, Unset):
            connector_config_id = UNSET
        elif isinstance(self.connector_config_id, UUID):
            connector_config_id = str(self.connector_config_id)
        else:
            connector_config_id = self.connector_config_id

        content_hash: None | str | Unset
        if isinstance(self.content_hash, Unset):
            content_hash = UNSET
        else:
            content_hash = self.content_hash

        document_id: None | str | Unset
        if isinstance(self.document_id, Unset):
            document_id = UNSET
        elif isinstance(self.document_id, UUID):
            document_id = str(self.document_id)
        else:
            document_id = self.document_id

        expected_schema: list[dict[str, Any]] | None | Unset
        if isinstance(self.expected_schema, Unset):
            expected_schema = UNSET
        elif isinstance(self.expected_schema, list):
            expected_schema = []
            for expected_schema_type_0_item_data in self.expected_schema:
                expected_schema_type_0_item = expected_schema_type_0_item_data.to_dict()
                expected_schema.append(expected_schema_type_0_item)

        else:
            expected_schema = self.expected_schema

        iceberg_maintenance: dict[str, Any] | None | Unset
        if isinstance(self.iceberg_maintenance, Unset):
            iceberg_maintenance = UNSET
        elif isinstance(self.iceberg_maintenance, DataTableReadIcebergMaintenanceType0):
            iceberg_maintenance = self.iceberg_maintenance.to_dict()
        else:
            iceberg_maintenance = self.iceberg_maintenance

        live_transaction_id: None | str | Unset
        if isinstance(self.live_transaction_id, Unset):
            live_transaction_id = UNSET
        elif isinstance(self.live_transaction_id, UUID):
            live_transaction_id = str(self.live_transaction_id)
        else:
            live_transaction_id = self.live_transaction_id

        project_branch_id: None | str | Unset
        if isinstance(self.project_branch_id, Unset):
            project_branch_id = UNSET
        elif isinstance(self.project_branch_id, UUID):
            project_branch_id = str(self.project_branch_id)
        else:
            project_branch_id = self.project_branch_id

        row_count: int | None | Unset
        if isinstance(self.row_count, Unset):
            row_count = UNSET
        else:
            row_count = self.row_count

        schema_overrides: dict[str, Any] | None | Unset
        if isinstance(self.schema_overrides, Unset):
            schema_overrides = UNSET
        elif isinstance(self.schema_overrides, DataTableReadSchemaOverridesType0):
            schema_overrides = self.schema_overrides.to_dict()
        else:
            schema_overrides = self.schema_overrides

        source_path: None | str | Unset
        if isinstance(self.source_path, Unset):
            source_path = UNSET
        else:
            source_path = self.source_path

        storage_format = self.storage_format

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "columns": columns,
                "display_name": display_name,
                "id": id,
                "project_id": project_id,
                "source_filename": source_filename,
                "status": status,
            }
        )
        if archived_at is not UNSET:
            field_dict["archived_at"] = archived_at
        if archived_parquet_key is not UNSET:
            field_dict["archived_parquet_key"] = archived_parquet_key
        if column_count is not UNSET:
            field_dict["column_count"] = column_count
        if connector_config_id is not UNSET:
            field_dict["connector_config_id"] = connector_config_id
        if content_hash is not UNSET:
            field_dict["content_hash"] = content_hash
        if document_id is not UNSET:
            field_dict["document_id"] = document_id
        if expected_schema is not UNSET:
            field_dict["expected_schema"] = expected_schema
        if iceberg_maintenance is not UNSET:
            field_dict["iceberg_maintenance"] = iceberg_maintenance
        if live_transaction_id is not UNSET:
            field_dict["live_transaction_id"] = live_transaction_id
        if project_branch_id is not UNSET:
            field_dict["project_branch_id"] = project_branch_id
        if row_count is not UNSET:
            field_dict["row_count"] = row_count
        if schema_overrides is not UNSET:
            field_dict["schema_overrides"] = schema_overrides
        if source_path is not UNSET:
            field_dict["source_path"] = source_path
        if storage_format is not UNSET:
            field_dict["storage_format"] = storage_format

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.data_table_read_columns_item import DataTableReadColumnsItem  # noqa: PLC0415
        from ..models.data_table_read_expected_schema_type_0_item import DataTableReadExpectedSchemaType0Item  # noqa: PLC0415
        from ..models.data_table_read_iceberg_maintenance_type_0 import DataTableReadIcebergMaintenanceType0  # noqa: PLC0415
        from ..models.data_table_read_schema_overrides_type_0 import DataTableReadSchemaOverridesType0  # noqa: PLC0415

        d = dict(src_dict)
        columns = []
        _columns = d.pop("columns")
        for columns_item_data in _columns:
            columns_item = DataTableReadColumnsItem.from_dict(columns_item_data)

            columns.append(columns_item)

        display_name = d.pop("display_name")

        id = UUID(d.pop("id"))

        project_id = UUID(d.pop("project_id"))

        source_filename = d.pop("source_filename")

        status = d.pop("status")

        def _parse_archived_at(data: object) -> datetime.datetime | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                archived_at_type_0 = datetime.datetime.fromisoformat(data)

                return archived_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None | Unset, data)

        archived_at = _parse_archived_at(d.pop("archived_at", UNSET))

        def _parse_archived_parquet_key(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        archived_parquet_key = _parse_archived_parquet_key(d.pop("archived_parquet_key", UNSET))

        def _parse_column_count(data: object) -> int | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(int | None | Unset, data)

        column_count = _parse_column_count(d.pop("column_count", UNSET))

        def _parse_connector_config_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                connector_config_id_type_0 = UUID(data)

                return connector_config_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        connector_config_id = _parse_connector_config_id(d.pop("connector_config_id", UNSET))

        def _parse_content_hash(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        content_hash = _parse_content_hash(d.pop("content_hash", UNSET))

        def _parse_document_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                document_id_type_0 = UUID(data)

                return document_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        document_id = _parse_document_id(d.pop("document_id", UNSET))

        def _parse_expected_schema(data: object) -> list[DataTableReadExpectedSchemaType0Item] | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, list):
                    raise TypeError()
                expected_schema_type_0 = []
                _expected_schema_type_0 = data
                for expected_schema_type_0_item_data in _expected_schema_type_0:
                    expected_schema_type_0_item = DataTableReadExpectedSchemaType0Item.from_dict(
                        expected_schema_type_0_item_data
                    )

                    expected_schema_type_0.append(expected_schema_type_0_item)

                return expected_schema_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[DataTableReadExpectedSchemaType0Item] | None | Unset, data)

        expected_schema = _parse_expected_schema(d.pop("expected_schema", UNSET))

        def _parse_iceberg_maintenance(data: object) -> DataTableReadIcebergMaintenanceType0 | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                iceberg_maintenance_type_0 = DataTableReadIcebergMaintenanceType0.from_dict(data)

                return iceberg_maintenance_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(DataTableReadIcebergMaintenanceType0 | None | Unset, data)

        iceberg_maintenance = _parse_iceberg_maintenance(d.pop("iceberg_maintenance", UNSET))

        def _parse_live_transaction_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                live_transaction_id_type_0 = UUID(data)

                return live_transaction_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        live_transaction_id = _parse_live_transaction_id(d.pop("live_transaction_id", UNSET))

        def _parse_project_branch_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                project_branch_id_type_0 = UUID(data)

                return project_branch_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        project_branch_id = _parse_project_branch_id(d.pop("project_branch_id", UNSET))

        def _parse_row_count(data: object) -> int | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(int | None | Unset, data)

        row_count = _parse_row_count(d.pop("row_count", UNSET))

        def _parse_schema_overrides(data: object) -> DataTableReadSchemaOverridesType0 | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                schema_overrides_type_0 = DataTableReadSchemaOverridesType0.from_dict(data)

                return schema_overrides_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(DataTableReadSchemaOverridesType0 | None | Unset, data)

        schema_overrides = _parse_schema_overrides(d.pop("schema_overrides", UNSET))

        def _parse_source_path(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        source_path = _parse_source_path(d.pop("source_path", UNSET))

        storage_format = d.pop("storage_format", UNSET)

        data_table_read = cls(
            columns=columns,
            display_name=display_name,
            id=id,
            project_id=project_id,
            source_filename=source_filename,
            status=status,
            archived_at=archived_at,
            archived_parquet_key=archived_parquet_key,
            column_count=column_count,
            connector_config_id=connector_config_id,
            content_hash=content_hash,
            document_id=document_id,
            expected_schema=expected_schema,
            iceberg_maintenance=iceberg_maintenance,
            live_transaction_id=live_transaction_id,
            project_branch_id=project_branch_id,
            row_count=row_count,
            schema_overrides=schema_overrides,
            source_path=source_path,
            storage_format=storage_format,
        )

        data_table_read.additional_properties = d
        return data_table_read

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
