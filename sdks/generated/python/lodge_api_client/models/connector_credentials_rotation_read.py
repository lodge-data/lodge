from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.connector_credentials_rotation_read_waiting_reason_type_0 import (
    ConnectorCredentialsRotationReadWaitingReasonType0,
)
from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.connection_test_read import ConnectionTestRead
    from ..models.connector_credentials_rotation_read_config_json_type_0 import (
        ConnectorCredentialsRotationReadConfigJsonType0,
    )
    from ..models.connector_credentials_rotation_read_last_sync_summary_type_0 import (
        ConnectorCredentialsRotationReadLastSyncSummaryType0,
    )


T = TypeVar("T", bound="ConnectorCredentialsRotationRead")


@_attrs_define
class ConnectorCredentialsRotationRead:
    """The saved connection, plus whether it works with the new credentials.

    Attributes:
        connection_test (ConnectionTestRead): What the connection test after saving credentials found.
        connector_type (str):
        consecutive_failures (int):
        created_at (datetime.datetime):
        display_name (str):
        id (UUID):
        project_id (UUID):
        status (str):
        updated_at (datetime.datetime):
        account_id (None | Unset | UUID):
        config_json (ConnectorCredentialsRotationReadConfigJsonType0 | None | Unset):
        credentials_saved_by (None | Unset | UUID):
        credentials_saved_by_name (None | str | Unset):
        last_error_at (datetime.datetime | None | Unset):
        last_error_kind (None | str | Unset):
        last_sync_at (datetime.datetime | None | Unset):
        last_sync_summary (ConnectorCredentialsRotationReadLastSyncSummaryType0 | None | Unset):
        previous_provider_login (None | str | Unset):
        project_branch_id (None | Unset | UUID):
        provider_login (None | str | Unset):
        reads_only_file_ids (list[str] | Unset): Google Drive only: when the connection names no folder or file but
            turns files on one by one in ingest_overrides, the ids of the only files its syncs read. Empty when it names its
            folders or files, or reads everything.
        waiting_events (int | Unset): Events this connection received that wait because no running pipeline reads them.
            A connection never syncs on its own: create or resume a pipeline whose sync step uses it. Default: 0.
        waiting_events_capped (bool | Unset): True when there are more waiting events than counted. Default: False.
        waiting_pipeline_id (None | Unset | UUID): The paused pipeline that would read the waiting events.
        waiting_reason (ConnectorCredentialsRotationReadWaitingReasonType0 | None | Unset): no_listener: no pipeline
            listens for this connection's input; listener_paused: the pipeline that listens has its automatic starts paused.
    """

    connection_test: ConnectionTestRead
    connector_type: str
    consecutive_failures: int
    created_at: datetime.datetime
    display_name: str
    id: UUID
    project_id: UUID
    status: str
    updated_at: datetime.datetime
    account_id: None | Unset | UUID = UNSET
    config_json: ConnectorCredentialsRotationReadConfigJsonType0 | None | Unset = UNSET
    credentials_saved_by: None | Unset | UUID = UNSET
    credentials_saved_by_name: None | str | Unset = UNSET
    last_error_at: datetime.datetime | None | Unset = UNSET
    last_error_kind: None | str | Unset = UNSET
    last_sync_at: datetime.datetime | None | Unset = UNSET
    last_sync_summary: ConnectorCredentialsRotationReadLastSyncSummaryType0 | None | Unset = UNSET
    previous_provider_login: None | str | Unset = UNSET
    project_branch_id: None | Unset | UUID = UNSET
    provider_login: None | str | Unset = UNSET
    reads_only_file_ids: list[str] | Unset = UNSET
    waiting_events: int | Unset = 0
    waiting_events_capped: bool | Unset = False
    waiting_pipeline_id: None | Unset | UUID = UNSET
    waiting_reason: ConnectorCredentialsRotationReadWaitingReasonType0 | None | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.connector_credentials_rotation_read_config_json_type_0 import (
            ConnectorCredentialsRotationReadConfigJsonType0,  # noqa: PLC0415
        )
        from ..models.connector_credentials_rotation_read_last_sync_summary_type_0 import (
            ConnectorCredentialsRotationReadLastSyncSummaryType0,  # noqa: PLC0415
        )

        connection_test = self.connection_test.to_dict()

        connector_type = self.connector_type

        consecutive_failures = self.consecutive_failures

        created_at = self.created_at.isoformat()

        display_name = self.display_name

        id = str(self.id)

        project_id = str(self.project_id)

        status = self.status

        updated_at = self.updated_at.isoformat()

        account_id: None | str | Unset
        if isinstance(self.account_id, Unset):
            account_id = UNSET
        elif isinstance(self.account_id, UUID):
            account_id = str(self.account_id)
        else:
            account_id = self.account_id

        config_json: dict[str, Any] | None | Unset
        if isinstance(self.config_json, Unset):
            config_json = UNSET
        elif isinstance(self.config_json, ConnectorCredentialsRotationReadConfigJsonType0):
            config_json = self.config_json.to_dict()
        else:
            config_json = self.config_json

        credentials_saved_by: None | str | Unset
        if isinstance(self.credentials_saved_by, Unset):
            credentials_saved_by = UNSET
        elif isinstance(self.credentials_saved_by, UUID):
            credentials_saved_by = str(self.credentials_saved_by)
        else:
            credentials_saved_by = self.credentials_saved_by

        credentials_saved_by_name: None | str | Unset
        if isinstance(self.credentials_saved_by_name, Unset):
            credentials_saved_by_name = UNSET
        else:
            credentials_saved_by_name = self.credentials_saved_by_name

        last_error_at: None | str | Unset
        if isinstance(self.last_error_at, Unset):
            last_error_at = UNSET
        elif isinstance(self.last_error_at, datetime.datetime):
            last_error_at = self.last_error_at.isoformat()
        else:
            last_error_at = self.last_error_at

        last_error_kind: None | str | Unset
        if isinstance(self.last_error_kind, Unset):
            last_error_kind = UNSET
        else:
            last_error_kind = self.last_error_kind

        last_sync_at: None | str | Unset
        if isinstance(self.last_sync_at, Unset):
            last_sync_at = UNSET
        elif isinstance(self.last_sync_at, datetime.datetime):
            last_sync_at = self.last_sync_at.isoformat()
        else:
            last_sync_at = self.last_sync_at

        last_sync_summary: dict[str, Any] | None | Unset
        if isinstance(self.last_sync_summary, Unset):
            last_sync_summary = UNSET
        elif isinstance(self.last_sync_summary, ConnectorCredentialsRotationReadLastSyncSummaryType0):
            last_sync_summary = self.last_sync_summary.to_dict()
        else:
            last_sync_summary = self.last_sync_summary

        previous_provider_login: None | str | Unset
        if isinstance(self.previous_provider_login, Unset):
            previous_provider_login = UNSET
        else:
            previous_provider_login = self.previous_provider_login

        project_branch_id: None | str | Unset
        if isinstance(self.project_branch_id, Unset):
            project_branch_id = UNSET
        elif isinstance(self.project_branch_id, UUID):
            project_branch_id = str(self.project_branch_id)
        else:
            project_branch_id = self.project_branch_id

        provider_login: None | str | Unset
        if isinstance(self.provider_login, Unset):
            provider_login = UNSET
        else:
            provider_login = self.provider_login

        reads_only_file_ids: list[str] | Unset = UNSET
        if not isinstance(self.reads_only_file_ids, Unset):
            reads_only_file_ids = self.reads_only_file_ids

        waiting_events = self.waiting_events

        waiting_events_capped = self.waiting_events_capped

        waiting_pipeline_id: None | str | Unset
        if isinstance(self.waiting_pipeline_id, Unset):
            waiting_pipeline_id = UNSET
        elif isinstance(self.waiting_pipeline_id, UUID):
            waiting_pipeline_id = str(self.waiting_pipeline_id)
        else:
            waiting_pipeline_id = self.waiting_pipeline_id

        waiting_reason: None | str | Unset
        if isinstance(self.waiting_reason, Unset):
            waiting_reason = UNSET
        elif isinstance(self.waiting_reason, ConnectorCredentialsRotationReadWaitingReasonType0):
            waiting_reason = self.waiting_reason.value
        else:
            waiting_reason = self.waiting_reason

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "connection_test": connection_test,
                "connector_type": connector_type,
                "consecutive_failures": consecutive_failures,
                "created_at": created_at,
                "display_name": display_name,
                "id": id,
                "project_id": project_id,
                "status": status,
                "updated_at": updated_at,
            }
        )
        if account_id is not UNSET:
            field_dict["account_id"] = account_id
        if config_json is not UNSET:
            field_dict["config_json"] = config_json
        if credentials_saved_by is not UNSET:
            field_dict["credentials_saved_by"] = credentials_saved_by
        if credentials_saved_by_name is not UNSET:
            field_dict["credentials_saved_by_name"] = credentials_saved_by_name
        if last_error_at is not UNSET:
            field_dict["last_error_at"] = last_error_at
        if last_error_kind is not UNSET:
            field_dict["last_error_kind"] = last_error_kind
        if last_sync_at is not UNSET:
            field_dict["last_sync_at"] = last_sync_at
        if last_sync_summary is not UNSET:
            field_dict["last_sync_summary"] = last_sync_summary
        if previous_provider_login is not UNSET:
            field_dict["previous_provider_login"] = previous_provider_login
        if project_branch_id is not UNSET:
            field_dict["project_branch_id"] = project_branch_id
        if provider_login is not UNSET:
            field_dict["provider_login"] = provider_login
        if reads_only_file_ids is not UNSET:
            field_dict["reads_only_file_ids"] = reads_only_file_ids
        if waiting_events is not UNSET:
            field_dict["waiting_events"] = waiting_events
        if waiting_events_capped is not UNSET:
            field_dict["waiting_events_capped"] = waiting_events_capped
        if waiting_pipeline_id is not UNSET:
            field_dict["waiting_pipeline_id"] = waiting_pipeline_id
        if waiting_reason is not UNSET:
            field_dict["waiting_reason"] = waiting_reason

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.connection_test_read import ConnectionTestRead  # noqa: PLC0415
        from ..models.connector_credentials_rotation_read_config_json_type_0 import (
            ConnectorCredentialsRotationReadConfigJsonType0,  # noqa: PLC0415
        )
        from ..models.connector_credentials_rotation_read_last_sync_summary_type_0 import (
            ConnectorCredentialsRotationReadLastSyncSummaryType0,  # noqa: PLC0415
        )

        d = dict(src_dict)
        connection_test = ConnectionTestRead.from_dict(d.pop("connection_test"))

        connector_type = d.pop("connector_type")

        consecutive_failures = d.pop("consecutive_failures")

        created_at = datetime.datetime.fromisoformat(d.pop("created_at"))

        display_name = d.pop("display_name")

        id = UUID(d.pop("id"))

        project_id = UUID(d.pop("project_id"))

        status = d.pop("status")

        updated_at = datetime.datetime.fromisoformat(d.pop("updated_at"))

        def _parse_account_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                account_id_type_0 = UUID(data)

                return account_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        account_id = _parse_account_id(d.pop("account_id", UNSET))

        def _parse_config_json(data: object) -> ConnectorCredentialsRotationReadConfigJsonType0 | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                config_json_type_0 = ConnectorCredentialsRotationReadConfigJsonType0.from_dict(data)

                return config_json_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(ConnectorCredentialsRotationReadConfigJsonType0 | None | Unset, data)

        config_json = _parse_config_json(d.pop("config_json", UNSET))

        def _parse_credentials_saved_by(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                credentials_saved_by_type_0 = UUID(data)

                return credentials_saved_by_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        credentials_saved_by = _parse_credentials_saved_by(d.pop("credentials_saved_by", UNSET))

        def _parse_credentials_saved_by_name(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        credentials_saved_by_name = _parse_credentials_saved_by_name(d.pop("credentials_saved_by_name", UNSET))

        def _parse_last_error_at(data: object) -> datetime.datetime | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                last_error_at_type_0 = datetime.datetime.fromisoformat(data)

                return last_error_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None | Unset, data)

        last_error_at = _parse_last_error_at(d.pop("last_error_at", UNSET))

        def _parse_last_error_kind(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        last_error_kind = _parse_last_error_kind(d.pop("last_error_kind", UNSET))

        def _parse_last_sync_at(data: object) -> datetime.datetime | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                last_sync_at_type_0 = datetime.datetime.fromisoformat(data)

                return last_sync_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None | Unset, data)

        last_sync_at = _parse_last_sync_at(d.pop("last_sync_at", UNSET))

        def _parse_last_sync_summary(
            data: object,
        ) -> ConnectorCredentialsRotationReadLastSyncSummaryType0 | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                last_sync_summary_type_0 = ConnectorCredentialsRotationReadLastSyncSummaryType0.from_dict(data)

                return last_sync_summary_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(ConnectorCredentialsRotationReadLastSyncSummaryType0 | None | Unset, data)

        last_sync_summary = _parse_last_sync_summary(d.pop("last_sync_summary", UNSET))

        def _parse_previous_provider_login(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        previous_provider_login = _parse_previous_provider_login(d.pop("previous_provider_login", UNSET))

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

        def _parse_provider_login(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        provider_login = _parse_provider_login(d.pop("provider_login", UNSET))

        reads_only_file_ids = cast(list[str], d.pop("reads_only_file_ids", UNSET))

        waiting_events = d.pop("waiting_events", UNSET)

        waiting_events_capped = d.pop("waiting_events_capped", UNSET)

        def _parse_waiting_pipeline_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                waiting_pipeline_id_type_0 = UUID(data)

                return waiting_pipeline_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        waiting_pipeline_id = _parse_waiting_pipeline_id(d.pop("waiting_pipeline_id", UNSET))

        def _parse_waiting_reason(data: object) -> ConnectorCredentialsRotationReadWaitingReasonType0 | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                waiting_reason_type_0 = ConnectorCredentialsRotationReadWaitingReasonType0(data)

                return waiting_reason_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(ConnectorCredentialsRotationReadWaitingReasonType0 | None | Unset, data)

        waiting_reason = _parse_waiting_reason(d.pop("waiting_reason", UNSET))

        connector_credentials_rotation_read = cls(
            connection_test=connection_test,
            connector_type=connector_type,
            consecutive_failures=consecutive_failures,
            created_at=created_at,
            display_name=display_name,
            id=id,
            project_id=project_id,
            status=status,
            updated_at=updated_at,
            account_id=account_id,
            config_json=config_json,
            credentials_saved_by=credentials_saved_by,
            credentials_saved_by_name=credentials_saved_by_name,
            last_error_at=last_error_at,
            last_error_kind=last_error_kind,
            last_sync_at=last_sync_at,
            last_sync_summary=last_sync_summary,
            previous_provider_login=previous_provider_login,
            project_branch_id=project_branch_id,
            provider_login=provider_login,
            reads_only_file_ids=reads_only_file_ids,
            waiting_events=waiting_events,
            waiting_events_capped=waiting_events_capped,
            waiting_pipeline_id=waiting_pipeline_id,
            waiting_reason=waiting_reason,
        )

        connector_credentials_rotation_read.additional_properties = d
        return connector_credentials_rotation_read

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
