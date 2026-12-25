from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define

from ..models.input_request_create_kind import InputRequestCreateKind
from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.input_request_create_payload import InputRequestCreatePayload
    from ..models.input_request_option import InputRequestOption


T = TypeVar("T", bound="InputRequestCreate")


@_attrs_define
class InputRequestCreate:
    """What an agent asks. Connections are set up on the Connections page.

    Attributes:
        kind (InputRequestCreateKind):
        title (str):
        body (str | Unset):  Default: ''.
        default_value (Any | Unset):
        engagement_id (None | Unset | UUID):
        options (list[InputRequestOption] | Unset):
        payload (InputRequestCreatePayload | Unset):
    """

    kind: InputRequestCreateKind
    title: str
    body: str | Unset = ""
    default_value: Any | Unset = UNSET
    engagement_id: None | Unset | UUID = UNSET
    options: list[InputRequestOption] | Unset = UNSET
    payload: InputRequestCreatePayload | Unset = UNSET

    def to_dict(self) -> dict[str, Any]:
        kind = self.kind.value

        title = self.title

        body = self.body

        default_value = self.default_value

        engagement_id: None | str | Unset
        if isinstance(self.engagement_id, Unset):
            engagement_id = UNSET
        elif isinstance(self.engagement_id, UUID):
            engagement_id = str(self.engagement_id)
        else:
            engagement_id = self.engagement_id

        options: list[dict[str, Any]] | Unset = UNSET
        if not isinstance(self.options, Unset):
            options = []
            for options_item_data in self.options:
                options_item = options_item_data.to_dict()
                options.append(options_item)

        payload: dict[str, Any] | Unset = UNSET
        if not isinstance(self.payload, Unset):
            payload = self.payload.to_dict()

        field_dict: dict[str, Any] = {}

        field_dict.update(
            {
                "kind": kind,
                "title": title,
            }
        )
        if body is not UNSET:
            field_dict["body"] = body
        if default_value is not UNSET:
            field_dict["default_value"] = default_value
        if engagement_id is not UNSET:
            field_dict["engagement_id"] = engagement_id
        if options is not UNSET:
            field_dict["options"] = options
        if payload is not UNSET:
            field_dict["payload"] = payload

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.input_request_create_payload import InputRequestCreatePayload  # noqa: PLC0415
        from ..models.input_request_option import InputRequestOption  # noqa: PLC0415

        d = dict(src_dict)
        kind = InputRequestCreateKind(d.pop("kind"))

        title = d.pop("title")

        body = d.pop("body", UNSET)

        default_value = d.pop("default_value", UNSET)

        def _parse_engagement_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                engagement_id_type_0 = UUID(data)

                return engagement_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        engagement_id = _parse_engagement_id(d.pop("engagement_id", UNSET))

        _options = d.pop("options", UNSET)
        options: list[InputRequestOption] | Unset = UNSET
        if _options is not UNSET:
            options = []
            for options_item_data in _options:
                options_item = InputRequestOption.from_dict(options_item_data)

                options.append(options_item)

        _payload = d.pop("payload", UNSET)
        payload: InputRequestCreatePayload | Unset
        if isinstance(_payload, Unset):
            payload = UNSET
        else:
            payload = InputRequestCreatePayload.from_dict(_payload)

        input_request_create = cls(
            kind=kind,
            title=title,
            body=body,
            default_value=default_value,
            engagement_id=engagement_id,
            options=options,
            payload=payload,
        )

        return input_request_create
