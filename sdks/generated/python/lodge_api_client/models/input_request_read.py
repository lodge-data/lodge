from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.input_request_read_kind import InputRequestReadKind
from ..models.input_request_read_requested_via import InputRequestReadRequestedVia
from ..models.input_request_read_status import InputRequestReadStatus

if TYPE_CHECKING:
    from ..models.input_request_option import InputRequestOption
    from ..models.input_request_read_payload import InputRequestReadPayload


T = TypeVar("T", bound="InputRequestRead")


@_attrs_define
class InputRequestRead:
    """
    Attributes:
        answer (Any):
        answered_at (datetime.datetime | None):
        answered_by_user_id (None | UUID):
        body (str):
        connector_type (None | str):
        conversation_id (None | UUID):
        created_at (datetime.datetime):
        default_value (Any):
        engagement_id (None | UUID):
        id (UUID):
        kind (InputRequestReadKind):
        options (list[InputRequestOption]):
        payload (InputRequestReadPayload):
        project_id (UUID):
        requested_by_user_id (None | UUID):
        requested_via (InputRequestReadRequestedVia):
        status (InputRequestReadStatus):
        title (str):
    """

    answer: Any
    answered_at: datetime.datetime | None
    answered_by_user_id: None | UUID
    body: str
    connector_type: None | str
    conversation_id: None | UUID
    created_at: datetime.datetime
    default_value: Any
    engagement_id: None | UUID
    id: UUID
    kind: InputRequestReadKind
    options: list[InputRequestOption]
    payload: InputRequestReadPayload
    project_id: UUID
    requested_by_user_id: None | UUID
    requested_via: InputRequestReadRequestedVia
    status: InputRequestReadStatus
    title: str
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        answer = self.answer

        answered_at: None | str
        if isinstance(self.answered_at, datetime.datetime):
            answered_at = self.answered_at.isoformat()
        else:
            answered_at = self.answered_at

        answered_by_user_id: None | str
        if isinstance(self.answered_by_user_id, UUID):
            answered_by_user_id = str(self.answered_by_user_id)
        else:
            answered_by_user_id = self.answered_by_user_id

        body = self.body

        connector_type: None | str
        connector_type = self.connector_type

        conversation_id: None | str
        if isinstance(self.conversation_id, UUID):
            conversation_id = str(self.conversation_id)
        else:
            conversation_id = self.conversation_id

        created_at = self.created_at.isoformat()

        default_value = self.default_value

        engagement_id: None | str
        if isinstance(self.engagement_id, UUID):
            engagement_id = str(self.engagement_id)
        else:
            engagement_id = self.engagement_id

        id = str(self.id)

        kind = self.kind.value

        options = []
        for options_item_data in self.options:
            options_item = options_item_data.to_dict()
            options.append(options_item)

        payload = self.payload.to_dict()

        project_id = str(self.project_id)

        requested_by_user_id: None | str
        if isinstance(self.requested_by_user_id, UUID):
            requested_by_user_id = str(self.requested_by_user_id)
        else:
            requested_by_user_id = self.requested_by_user_id

        requested_via = self.requested_via.value

        status = self.status.value

        title = self.title

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "answer": answer,
                "answered_at": answered_at,
                "answered_by_user_id": answered_by_user_id,
                "body": body,
                "connector_type": connector_type,
                "conversation_id": conversation_id,
                "created_at": created_at,
                "default_value": default_value,
                "engagement_id": engagement_id,
                "id": id,
                "kind": kind,
                "options": options,
                "payload": payload,
                "project_id": project_id,
                "requested_by_user_id": requested_by_user_id,
                "requested_via": requested_via,
                "status": status,
                "title": title,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.input_request_option import InputRequestOption  # noqa: PLC0415
        from ..models.input_request_read_payload import InputRequestReadPayload  # noqa: PLC0415

        d = dict(src_dict)
        answer = d.pop("answer")

        def _parse_answered_at(data: object) -> datetime.datetime | None:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                answered_at_type_0 = datetime.datetime.fromisoformat(data)

                return answered_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None, data)

        answered_at = _parse_answered_at(d.pop("answered_at"))

        def _parse_answered_by_user_id(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                answered_by_user_id_type_0 = UUID(data)

                return answered_by_user_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        answered_by_user_id = _parse_answered_by_user_id(d.pop("answered_by_user_id"))

        body = d.pop("body")

        def _parse_connector_type(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        connector_type = _parse_connector_type(d.pop("connector_type"))

        def _parse_conversation_id(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                conversation_id_type_0 = UUID(data)

                return conversation_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        conversation_id = _parse_conversation_id(d.pop("conversation_id"))

        created_at = datetime.datetime.fromisoformat(d.pop("created_at"))

        default_value = d.pop("default_value")

        def _parse_engagement_id(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                engagement_id_type_0 = UUID(data)

                return engagement_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        engagement_id = _parse_engagement_id(d.pop("engagement_id"))

        id = UUID(d.pop("id"))

        kind = InputRequestReadKind(d.pop("kind"))

        options = []
        _options = d.pop("options")
        for options_item_data in _options:
            options_item = InputRequestOption.from_dict(options_item_data)

            options.append(options_item)

        payload = InputRequestReadPayload.from_dict(d.pop("payload"))

        project_id = UUID(d.pop("project_id"))

        def _parse_requested_by_user_id(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                requested_by_user_id_type_0 = UUID(data)

                return requested_by_user_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        requested_by_user_id = _parse_requested_by_user_id(d.pop("requested_by_user_id"))

        requested_via = InputRequestReadRequestedVia(d.pop("requested_via"))

        status = InputRequestReadStatus(d.pop("status"))

        title = d.pop("title")

        input_request_read = cls(
            answer=answer,
            answered_at=answered_at,
            answered_by_user_id=answered_by_user_id,
            body=body,
            connector_type=connector_type,
            conversation_id=conversation_id,
            created_at=created_at,
            default_value=default_value,
            engagement_id=engagement_id,
            id=id,
            kind=kind,
            options=options,
            payload=payload,
            project_id=project_id,
            requested_by_user_id=requested_by_user_id,
            requested_via=requested_via,
            status=status,
            title=title,
        )

        input_request_read.additional_properties = d
        return input_request_read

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
