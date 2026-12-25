from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.access_change_requested_via import AccessChangeRequestedVia
from ..models.access_change_status import AccessChangeStatus

if TYPE_CHECKING:
    from ..models.access_change_applying_job import AccessChangeApplyingJob
    from ..models.access_change_operation import AccessChangeOperation
    from ..models.access_change_preview_job import AccessChangePreviewJob
    from ..models.access_change_result import AccessChangeResult


T = TypeVar("T", bound="AccessChange")


@_attrs_define
class AccessChange:
    """A drafted access change, its preview and what became of it.

    Attributes:
        applied_result (AccessChangeResult | None):
        applying (list[AccessChangeApplyingJob]):
        created_at (datetime.datetime):
        decided_at (datetime.datetime | None):
        decided_by_user_id (None | UUID):
        decision_note (None | str):
        finishing (bool): True while keys the change stopped using are removed.
        id (UUID):
        idempotency_key (None | str):
        input_request_id (None | UUID): The decision card that asks a person to approve this change.
        operations (list[AccessChangeOperation]):
        preview (AccessChangePreviewJob | None):
        project_id (UUID):
        requested_by_user_id (UUID):
        requested_via (AccessChangeRequestedVia):
        reverted_at (datetime.datetime | None):
        reverted_by_user_id (None | UUID):
        status (AccessChangeStatus):
        summary (str):
        title (str):
    """

    applied_result: AccessChangeResult | None
    applying: list[AccessChangeApplyingJob]
    created_at: datetime.datetime
    decided_at: datetime.datetime | None
    decided_by_user_id: None | UUID
    decision_note: None | str
    finishing: bool
    id: UUID
    idempotency_key: None | str
    input_request_id: None | UUID
    operations: list[AccessChangeOperation]
    preview: AccessChangePreviewJob | None
    project_id: UUID
    requested_by_user_id: UUID
    requested_via: AccessChangeRequestedVia
    reverted_at: datetime.datetime | None
    reverted_by_user_id: None | UUID
    status: AccessChangeStatus
    summary: str
    title: str
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.access_change_preview_job import AccessChangePreviewJob  # noqa: PLC0415
        from ..models.access_change_result import AccessChangeResult  # noqa: PLC0415

        applied_result: dict[str, Any] | None
        if isinstance(self.applied_result, AccessChangeResult):
            applied_result = self.applied_result.to_dict()
        else:
            applied_result = self.applied_result

        applying = []
        for applying_item_data in self.applying:
            applying_item = applying_item_data.to_dict()
            applying.append(applying_item)

        created_at = self.created_at.isoformat()

        decided_at: None | str
        if isinstance(self.decided_at, datetime.datetime):
            decided_at = self.decided_at.isoformat()
        else:
            decided_at = self.decided_at

        decided_by_user_id: None | str
        if isinstance(self.decided_by_user_id, UUID):
            decided_by_user_id = str(self.decided_by_user_id)
        else:
            decided_by_user_id = self.decided_by_user_id

        decision_note: None | str
        decision_note = self.decision_note

        finishing = self.finishing

        id = str(self.id)

        idempotency_key: None | str
        idempotency_key = self.idempotency_key

        input_request_id: None | str
        if isinstance(self.input_request_id, UUID):
            input_request_id = str(self.input_request_id)
        else:
            input_request_id = self.input_request_id

        operations = []
        for operations_item_data in self.operations:
            operations_item = operations_item_data.to_dict()
            operations.append(operations_item)

        preview: dict[str, Any] | None
        if isinstance(self.preview, AccessChangePreviewJob):
            preview = self.preview.to_dict()
        else:
            preview = self.preview

        project_id = str(self.project_id)

        requested_by_user_id = str(self.requested_by_user_id)

        requested_via = self.requested_via.value

        reverted_at: None | str
        if isinstance(self.reverted_at, datetime.datetime):
            reverted_at = self.reverted_at.isoformat()
        else:
            reverted_at = self.reverted_at

        reverted_by_user_id: None | str
        if isinstance(self.reverted_by_user_id, UUID):
            reverted_by_user_id = str(self.reverted_by_user_id)
        else:
            reverted_by_user_id = self.reverted_by_user_id

        status = self.status.value

        summary = self.summary

        title = self.title

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "applied_result": applied_result,
                "applying": applying,
                "created_at": created_at,
                "decided_at": decided_at,
                "decided_by_user_id": decided_by_user_id,
                "decision_note": decision_note,
                "finishing": finishing,
                "id": id,
                "idempotency_key": idempotency_key,
                "input_request_id": input_request_id,
                "operations": operations,
                "preview": preview,
                "project_id": project_id,
                "requested_by_user_id": requested_by_user_id,
                "requested_via": requested_via,
                "reverted_at": reverted_at,
                "reverted_by_user_id": reverted_by_user_id,
                "status": status,
                "summary": summary,
                "title": title,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.access_change_applying_job import AccessChangeApplyingJob  # noqa: PLC0415
        from ..models.access_change_operation import AccessChangeOperation  # noqa: PLC0415
        from ..models.access_change_preview_job import AccessChangePreviewJob  # noqa: PLC0415
        from ..models.access_change_result import AccessChangeResult  # noqa: PLC0415

        d = dict(src_dict)

        def _parse_applied_result(data: object) -> AccessChangeResult | None:
            if data is None:
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                applied_result_type_0 = AccessChangeResult.from_dict(data)

                return applied_result_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(AccessChangeResult | None, data)

        applied_result = _parse_applied_result(d.pop("applied_result"))

        applying = []
        _applying = d.pop("applying")
        for applying_item_data in _applying:
            applying_item = AccessChangeApplyingJob.from_dict(applying_item_data)

            applying.append(applying_item)

        created_at = datetime.datetime.fromisoformat(d.pop("created_at"))

        def _parse_decided_at(data: object) -> datetime.datetime | None:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                decided_at_type_0 = datetime.datetime.fromisoformat(data)

                return decided_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None, data)

        decided_at = _parse_decided_at(d.pop("decided_at"))

        def _parse_decided_by_user_id(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                decided_by_user_id_type_0 = UUID(data)

                return decided_by_user_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        decided_by_user_id = _parse_decided_by_user_id(d.pop("decided_by_user_id"))

        def _parse_decision_note(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        decision_note = _parse_decision_note(d.pop("decision_note"))

        finishing = d.pop("finishing")

        id = UUID(d.pop("id"))

        def _parse_idempotency_key(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        idempotency_key = _parse_idempotency_key(d.pop("idempotency_key"))

        def _parse_input_request_id(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                input_request_id_type_0 = UUID(data)

                return input_request_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        input_request_id = _parse_input_request_id(d.pop("input_request_id"))

        operations = []
        _operations = d.pop("operations")
        for operations_item_data in _operations:
            operations_item = AccessChangeOperation.from_dict(operations_item_data)

            operations.append(operations_item)

        def _parse_preview(data: object) -> AccessChangePreviewJob | None:
            if data is None:
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                preview_type_0 = AccessChangePreviewJob.from_dict(data)

                return preview_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(AccessChangePreviewJob | None, data)

        preview = _parse_preview(d.pop("preview"))

        project_id = UUID(d.pop("project_id"))

        requested_by_user_id = UUID(d.pop("requested_by_user_id"))

        requested_via = AccessChangeRequestedVia(d.pop("requested_via"))

        def _parse_reverted_at(data: object) -> datetime.datetime | None:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                reverted_at_type_0 = datetime.datetime.fromisoformat(data)

                return reverted_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None, data)

        reverted_at = _parse_reverted_at(d.pop("reverted_at"))

        def _parse_reverted_by_user_id(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                reverted_by_user_id_type_0 = UUID(data)

                return reverted_by_user_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        reverted_by_user_id = _parse_reverted_by_user_id(d.pop("reverted_by_user_id"))

        status = AccessChangeStatus(d.pop("status"))

        summary = d.pop("summary")

        title = d.pop("title")

        access_change = cls(
            applied_result=applied_result,
            applying=applying,
            created_at=created_at,
            decided_at=decided_at,
            decided_by_user_id=decided_by_user_id,
            decision_note=decision_note,
            finishing=finishing,
            id=id,
            idempotency_key=idempotency_key,
            input_request_id=input_request_id,
            operations=operations,
            preview=preview,
            project_id=project_id,
            requested_by_user_id=requested_by_user_id,
            requested_via=requested_via,
            reverted_at=reverted_at,
            reverted_by_user_id=reverted_by_user_id,
            status=status,
            summary=summary,
            title=title,
        )

        access_change.additional_properties = d
        return access_change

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
