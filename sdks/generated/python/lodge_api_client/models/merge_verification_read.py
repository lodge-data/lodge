from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

T = TypeVar("T", bound="MergeVerificationRead")


@_attrs_define
class MergeVerificationRead:
    """What the post-merge verification found (``report["verification"]``).

    ``status`` is ``verified`` (the sampled Main views equal the branch's),
    ``differences`` (they do not, or Main holds dangling references; the merge
    stands and an operator acts), ``error`` or ``interrupted`` (the
    verification did not finish; the merge stands unverified) or ``pending``.

        Attributes:
            status (str):
            checked_at (None | str | Unset):
            compared_entities (int | Unset):  Default: 0.
            complete (bool | None | Unset):
            difference_count (int | Unset):  Default: 0.
            differences (list[str] | Unset):
            error (None | str | Unset):
            reference_problems (list[str] | Unset):
            residual_rows (int | Unset):  Default: 0.
            sampled_entities (int | Unset):  Default: 0.
    """

    status: str
    checked_at: None | str | Unset = UNSET
    compared_entities: int | Unset = 0
    complete: bool | None | Unset = UNSET
    difference_count: int | Unset = 0
    differences: list[str] | Unset = UNSET
    error: None | str | Unset = UNSET
    reference_problems: list[str] | Unset = UNSET
    residual_rows: int | Unset = 0
    sampled_entities: int | Unset = 0
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        status = self.status

        checked_at: None | str | Unset
        if isinstance(self.checked_at, Unset):
            checked_at = UNSET
        else:
            checked_at = self.checked_at

        compared_entities = self.compared_entities

        complete: bool | None | Unset
        if isinstance(self.complete, Unset):
            complete = UNSET
        else:
            complete = self.complete

        difference_count = self.difference_count

        differences: list[str] | Unset = UNSET
        if not isinstance(self.differences, Unset):
            differences = self.differences

        error: None | str | Unset
        if isinstance(self.error, Unset):
            error = UNSET
        else:
            error = self.error

        reference_problems: list[str] | Unset = UNSET
        if not isinstance(self.reference_problems, Unset):
            reference_problems = self.reference_problems

        residual_rows = self.residual_rows

        sampled_entities = self.sampled_entities

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "status": status,
            }
        )
        if checked_at is not UNSET:
            field_dict["checked_at"] = checked_at
        if compared_entities is not UNSET:
            field_dict["compared_entities"] = compared_entities
        if complete is not UNSET:
            field_dict["complete"] = complete
        if difference_count is not UNSET:
            field_dict["difference_count"] = difference_count
        if differences is not UNSET:
            field_dict["differences"] = differences
        if error is not UNSET:
            field_dict["error"] = error
        if reference_problems is not UNSET:
            field_dict["reference_problems"] = reference_problems
        if residual_rows is not UNSET:
            field_dict["residual_rows"] = residual_rows
        if sampled_entities is not UNSET:
            field_dict["sampled_entities"] = sampled_entities

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        status = d.pop("status")

        def _parse_checked_at(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        checked_at = _parse_checked_at(d.pop("checked_at", UNSET))

        compared_entities = d.pop("compared_entities", UNSET)

        def _parse_complete(data: object) -> bool | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(bool | None | Unset, data)

        complete = _parse_complete(d.pop("complete", UNSET))

        difference_count = d.pop("difference_count", UNSET)

        differences = cast(list[str], d.pop("differences", UNSET))

        def _parse_error(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        error = _parse_error(d.pop("error", UNSET))

        reference_problems = cast(list[str], d.pop("reference_problems", UNSET))

        residual_rows = d.pop("residual_rows", UNSET)

        sampled_entities = d.pop("sampled_entities", UNSET)

        merge_verification_read = cls(
            status=status,
            checked_at=checked_at,
            compared_entities=compared_entities,
            complete=complete,
            difference_count=difference_count,
            differences=differences,
            error=error,
            reference_problems=reference_problems,
            residual_rows=residual_rows,
            sampled_entities=sampled_entities,
        )

        merge_verification_read.additional_properties = d
        return merge_verification_read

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
