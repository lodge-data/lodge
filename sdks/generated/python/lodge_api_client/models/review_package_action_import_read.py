from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

if TYPE_CHECKING:
    from ..models.review_package_action_import_read_errors_item import ReviewPackageActionImportReadErrorsItem
    from ..models.review_package_action_import_read_stats import ReviewPackageActionImportReadStats


T = TypeVar("T", bound="ReviewPackageActionImportRead")


@_attrs_define
class ReviewPackageActionImportRead:
    """
    Attributes:
        applied (bool):
        batch_id (None | str):
        created_at (datetime.datetime):
        errors (list[ReviewPackageActionImportReadErrorsItem]):
        schema (str):
        stats (ReviewPackageActionImportReadStats):
        verdict (str):
    """

    applied: bool
    batch_id: None | str
    created_at: datetime.datetime
    errors: list[ReviewPackageActionImportReadErrorsItem]
    schema: str
    stats: ReviewPackageActionImportReadStats
    verdict: str
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        applied = self.applied

        batch_id: None | str
        batch_id = self.batch_id

        created_at = self.created_at.isoformat()

        errors = []
        for errors_item_data in self.errors:
            errors_item = errors_item_data.to_dict()
            errors.append(errors_item)

        schema = self.schema

        stats = self.stats.to_dict()

        verdict = self.verdict

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "applied": applied,
                "batch_id": batch_id,
                "created_at": created_at,
                "errors": errors,
                "schema": schema,
                "stats": stats,
                "verdict": verdict,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.review_package_action_import_read_errors_item import ReviewPackageActionImportReadErrorsItem  # noqa: PLC0415
        from ..models.review_package_action_import_read_stats import ReviewPackageActionImportReadStats  # noqa: PLC0415

        d = dict(src_dict)
        applied = d.pop("applied")

        def _parse_batch_id(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        batch_id = _parse_batch_id(d.pop("batch_id"))

        created_at = datetime.datetime.fromisoformat(d.pop("created_at"))

        errors = []
        _errors = d.pop("errors")
        for errors_item_data in _errors:
            errors_item = ReviewPackageActionImportReadErrorsItem.from_dict(errors_item_data)

            errors.append(errors_item)

        schema = d.pop("schema")

        stats = ReviewPackageActionImportReadStats.from_dict(d.pop("stats"))

        verdict = d.pop("verdict")

        review_package_action_import_read = cls(
            applied=applied,
            batch_id=batch_id,
            created_at=created_at,
            errors=errors,
            schema=schema,
            stats=stats,
            verdict=verdict,
        )

        review_package_action_import_read.additional_properties = d
        return review_package_action_import_read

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
