from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

T = TypeVar("T", bound="ResolutionCandidateStoragePolicy")


@_attrs_define
class ResolutionCandidateStoragePolicy:
    """Which candidate rows a run persists for later reads.

    Attributes:
        mode (None | str | Unset):
        persist_actions (list[str] | None | Unset): Candidate actions stored as rows (review, auto_merge, cannot_link,
            ...).
        persist_review_samples (bool | None | Unset):
        retain_actions (list[str] | None | Unset):
    """

    mode: None | str | Unset = UNSET
    persist_actions: list[str] | None | Unset = UNSET
    persist_review_samples: bool | None | Unset = UNSET
    retain_actions: list[str] | None | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        mode: None | str | Unset
        if isinstance(self.mode, Unset):
            mode = UNSET
        else:
            mode = self.mode

        persist_actions: list[str] | None | Unset
        if isinstance(self.persist_actions, Unset):
            persist_actions = UNSET
        elif isinstance(self.persist_actions, list):
            persist_actions = self.persist_actions

        else:
            persist_actions = self.persist_actions

        persist_review_samples: bool | None | Unset
        if isinstance(self.persist_review_samples, Unset):
            persist_review_samples = UNSET
        else:
            persist_review_samples = self.persist_review_samples

        retain_actions: list[str] | None | Unset
        if isinstance(self.retain_actions, Unset):
            retain_actions = UNSET
        elif isinstance(self.retain_actions, list):
            retain_actions = self.retain_actions

        else:
            retain_actions = self.retain_actions

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update({})
        if mode is not UNSET:
            field_dict["mode"] = mode
        if persist_actions is not UNSET:
            field_dict["persist_actions"] = persist_actions
        if persist_review_samples is not UNSET:
            field_dict["persist_review_samples"] = persist_review_samples
        if retain_actions is not UNSET:
            field_dict["retain_actions"] = retain_actions

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)

        def _parse_mode(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        mode = _parse_mode(d.pop("mode", UNSET))

        def _parse_persist_actions(data: object) -> list[str] | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, list):
                    raise TypeError()
                persist_actions_type_0 = cast(list[str], data)

                return persist_actions_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[str] | None | Unset, data)

        persist_actions = _parse_persist_actions(d.pop("persist_actions", UNSET))

        def _parse_persist_review_samples(data: object) -> bool | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(bool | None | Unset, data)

        persist_review_samples = _parse_persist_review_samples(d.pop("persist_review_samples", UNSET))

        def _parse_retain_actions(data: object) -> list[str] | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, list):
                    raise TypeError()
                retain_actions_type_0 = cast(list[str], data)

                return retain_actions_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[str] | None | Unset, data)

        retain_actions = _parse_retain_actions(d.pop("retain_actions", UNSET))

        resolution_candidate_storage_policy = cls(
            mode=mode,
            persist_actions=persist_actions,
            persist_review_samples=persist_review_samples,
            retain_actions=retain_actions,
        )

        resolution_candidate_storage_policy.additional_properties = d
        return resolution_candidate_storage_policy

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
