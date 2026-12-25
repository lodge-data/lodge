from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.entity_profile_batch_result import EntityProfileBatchResult
    from ..models.entity_write_hint import EntityWriteHint


T = TypeVar("T", bound="EntityProfileBatchResponse")


@_attrs_define
class EntityProfileBatchResponse:
    """
    Attributes:
        failed (int):
        results (list[EntityProfileBatchResult]):
        succeeded (int):
        hints (list[EntityWriteHint] | Unset): Advisory, for the items that succeeded: text property values that name
            another record, where a dated relationship is probably meant, and properties the entity's type does not declare.
    """

    failed: int
    results: list[EntityProfileBatchResult]
    succeeded: int
    hints: list[EntityWriteHint] | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        failed = self.failed

        results = []
        for results_item_data in self.results:
            results_item = results_item_data.to_dict()
            results.append(results_item)

        succeeded = self.succeeded

        hints: list[dict[str, Any]] | Unset = UNSET
        if not isinstance(self.hints, Unset):
            hints = []
            for hints_item_data in self.hints:
                hints_item = hints_item_data.to_dict()
                hints.append(hints_item)

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "failed": failed,
                "results": results,
                "succeeded": succeeded,
            }
        )
        if hints is not UNSET:
            field_dict["hints"] = hints

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.entity_profile_batch_result import EntityProfileBatchResult  # noqa: PLC0415
        from ..models.entity_write_hint import EntityWriteHint  # noqa: PLC0415

        d = dict(src_dict)
        failed = d.pop("failed")

        results = []
        _results = d.pop("results")
        for results_item_data in _results:
            results_item = EntityProfileBatchResult.from_dict(results_item_data)

            results.append(results_item)

        succeeded = d.pop("succeeded")

        _hints = d.pop("hints", UNSET)
        hints: list[EntityWriteHint] | Unset = UNSET
        if _hints is not UNSET:
            hints = []
            for hints_item_data in _hints:
                hints_item = EntityWriteHint.from_dict(hints_item_data)

                hints.append(hints_item)

        entity_profile_batch_response = cls(
            failed=failed,
            results=results,
            succeeded=succeeded,
            hints=hints,
        )

        entity_profile_batch_response.additional_properties = d
        return entity_profile_batch_response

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
