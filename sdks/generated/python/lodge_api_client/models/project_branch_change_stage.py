from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.project_branch_change_stage_state_type_0 import ProjectBranchChangeStageStateType0
from ..types import UNSET, Unset

T = TypeVar("T", bound="ProjectBranchChangeStage")


@_attrs_define
class ProjectBranchChangeStage:
    """Stage or unstage listed changes, or every change matching the review filters.

    Attributes:
        staged (bool):
        all_matching (bool | Unset):  Default: False.
        change_ids (list[UUID] | None | Unset):
        kind (None | str | Unset):
        limit (int | None | Unset):
        search (None | str | Unset):
        state (None | ProjectBranchChangeStageStateType0 | Unset):
    """

    staged: bool
    all_matching: bool | Unset = False
    change_ids: list[UUID] | None | Unset = UNSET
    kind: None | str | Unset = UNSET
    limit: int | None | Unset = UNSET
    search: None | str | Unset = UNSET
    state: None | ProjectBranchChangeStageStateType0 | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        staged = self.staged

        all_matching = self.all_matching

        change_ids: list[str] | None | Unset
        if isinstance(self.change_ids, Unset):
            change_ids = UNSET
        elif isinstance(self.change_ids, list):
            change_ids = []
            for change_ids_type_0_item_data in self.change_ids:
                change_ids_type_0_item = str(change_ids_type_0_item_data)
                change_ids.append(change_ids_type_0_item)

        else:
            change_ids = self.change_ids

        kind: None | str | Unset
        if isinstance(self.kind, Unset):
            kind = UNSET
        else:
            kind = self.kind

        limit: int | None | Unset
        if isinstance(self.limit, Unset):
            limit = UNSET
        else:
            limit = self.limit

        search: None | str | Unset
        if isinstance(self.search, Unset):
            search = UNSET
        else:
            search = self.search

        state: None | str | Unset
        if isinstance(self.state, Unset):
            state = UNSET
        elif isinstance(self.state, ProjectBranchChangeStageStateType0):
            state = self.state.value
        else:
            state = self.state

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "staged": staged,
            }
        )
        if all_matching is not UNSET:
            field_dict["all_matching"] = all_matching
        if change_ids is not UNSET:
            field_dict["change_ids"] = change_ids
        if kind is not UNSET:
            field_dict["kind"] = kind
        if limit is not UNSET:
            field_dict["limit"] = limit
        if search is not UNSET:
            field_dict["search"] = search
        if state is not UNSET:
            field_dict["state"] = state

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        staged = d.pop("staged")

        all_matching = d.pop("all_matching", UNSET)

        def _parse_change_ids(data: object) -> list[UUID] | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, list):
                    raise TypeError()
                change_ids_type_0 = []
                _change_ids_type_0 = data
                for change_ids_type_0_item_data in _change_ids_type_0:
                    change_ids_type_0_item = UUID(change_ids_type_0_item_data)

                    change_ids_type_0.append(change_ids_type_0_item)

                return change_ids_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[UUID] | None | Unset, data)

        change_ids = _parse_change_ids(d.pop("change_ids", UNSET))

        def _parse_kind(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        kind = _parse_kind(d.pop("kind", UNSET))

        def _parse_limit(data: object) -> int | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(int | None | Unset, data)

        limit = _parse_limit(d.pop("limit", UNSET))

        def _parse_search(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        search = _parse_search(d.pop("search", UNSET))

        def _parse_state(data: object) -> None | ProjectBranchChangeStageStateType0 | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                state_type_0 = ProjectBranchChangeStageStateType0(data)

                return state_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | ProjectBranchChangeStageStateType0 | Unset, data)

        state = _parse_state(d.pop("state", UNSET))

        project_branch_change_stage = cls(
            staged=staged,
            all_matching=all_matching,
            change_ids=change_ids,
            kind=kind,
            limit=limit,
            search=search,
            state=state,
        )

        project_branch_change_stage.additional_properties = d
        return project_branch_change_stage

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
