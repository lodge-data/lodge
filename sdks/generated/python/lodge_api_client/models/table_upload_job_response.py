from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

T = TypeVar("T", bound="TableUploadJobResponse")


@_attrs_define
class TableUploadJobResponse:
    """The async-enqueue response shape. Clients poll /jobs/{job_id}
    until status is ``complete`` or ``failed``; on success
    ``result_details.datatable_id`` is the new row.

    ``deduped`` is set when a same-content-hash live DataTable already
    exists in the project; in that case ``existing_table_id`` is the
    row the upload coalesced onto and the worker is NOT enqueued. The
    UI uses these to skip the progress modal and route straight to the
    detail page.

        Attributes:
            status (str):
            deduped (bool | Unset):  Default: False.
            existing_table_id (None | Unset | UUID):
            job_id (None | Unset | UUID):
    """

    status: str
    deduped: bool | Unset = False
    existing_table_id: None | Unset | UUID = UNSET
    job_id: None | Unset | UUID = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        status = self.status

        deduped = self.deduped

        existing_table_id: None | str | Unset
        if isinstance(self.existing_table_id, Unset):
            existing_table_id = UNSET
        elif isinstance(self.existing_table_id, UUID):
            existing_table_id = str(self.existing_table_id)
        else:
            existing_table_id = self.existing_table_id

        job_id: None | str | Unset
        if isinstance(self.job_id, Unset):
            job_id = UNSET
        elif isinstance(self.job_id, UUID):
            job_id = str(self.job_id)
        else:
            job_id = self.job_id

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "status": status,
            }
        )
        if deduped is not UNSET:
            field_dict["deduped"] = deduped
        if existing_table_id is not UNSET:
            field_dict["existing_table_id"] = existing_table_id
        if job_id is not UNSET:
            field_dict["job_id"] = job_id

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        status = d.pop("status")

        deduped = d.pop("deduped", UNSET)

        def _parse_existing_table_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                existing_table_id_type_0 = UUID(data)

                return existing_table_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        existing_table_id = _parse_existing_table_id(d.pop("existing_table_id", UNSET))

        def _parse_job_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                job_id_type_0 = UUID(data)

                return job_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        job_id = _parse_job_id(d.pop("job_id", UNSET))

        table_upload_job_response = cls(
            status=status,
            deduped=deduped,
            existing_table_id=existing_table_id,
            job_id=job_id,
        )

        table_upload_job_response.additional_properties = d
        return table_upload_job_response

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
