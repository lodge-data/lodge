from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

T = TypeVar("T", bound="EntityResolutionRunCreate")


@_attrs_define
class EntityResolutionRunCreate:
    """
    Attributes:
        project_id (UUID):
        apply_auto_merge (bool | Unset): Apply the run's auto-merge decisions. False (the default) records them as
            proposed decisions for review without merging any entity. Default: False.
        contract_id (None | Unset | UUID):
        discard_human_decisions (int | None | Unset): A restart keeps every person's merge and cannot-link. To discard
            them as well, state their exact current count. A different count is refused with 409 naming the current one.
        entity_type_name (None | str | Unset):
        link_relationship_type (None | str | Unset): The active relationship type of this project that records a cross-
            project match. Its source side must be the run's entity type in this project and its target side must name
            target_project_id; its target entity type is the type matched there.
        restart_confirmation (None | str | Unset):
        restart_project_from_source (bool | Unset):  Default: False.
        run_to_convergence (bool | Unset):  Default: True.
        target_project_id (None | Unset | UUID): Match this project's records to records of another project of your
            organization instead of to each other. Needs link_relationship_type. A match is never a merge: it becomes a link
            of that type from this project's record to the other project's record (auto-applied when apply_auto_merge is
            true), and uncertain pairs go to this project's review queue. The run matches readable records on the source
            branch against readable records on the target project’s Main in one pass.
    """

    project_id: UUID
    apply_auto_merge: bool | Unset = False
    contract_id: None | Unset | UUID = UNSET
    discard_human_decisions: int | None | Unset = UNSET
    entity_type_name: None | str | Unset = UNSET
    link_relationship_type: None | str | Unset = UNSET
    restart_confirmation: None | str | Unset = UNSET
    restart_project_from_source: bool | Unset = False
    run_to_convergence: bool | Unset = True
    target_project_id: None | Unset | UUID = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        project_id = str(self.project_id)

        apply_auto_merge = self.apply_auto_merge

        contract_id: None | str | Unset
        if isinstance(self.contract_id, Unset):
            contract_id = UNSET
        elif isinstance(self.contract_id, UUID):
            contract_id = str(self.contract_id)
        else:
            contract_id = self.contract_id

        discard_human_decisions: int | None | Unset
        if isinstance(self.discard_human_decisions, Unset):
            discard_human_decisions = UNSET
        else:
            discard_human_decisions = self.discard_human_decisions

        entity_type_name: None | str | Unset
        if isinstance(self.entity_type_name, Unset):
            entity_type_name = UNSET
        else:
            entity_type_name = self.entity_type_name

        link_relationship_type: None | str | Unset
        if isinstance(self.link_relationship_type, Unset):
            link_relationship_type = UNSET
        else:
            link_relationship_type = self.link_relationship_type

        restart_confirmation: None | str | Unset
        if isinstance(self.restart_confirmation, Unset):
            restart_confirmation = UNSET
        else:
            restart_confirmation = self.restart_confirmation

        restart_project_from_source = self.restart_project_from_source

        run_to_convergence = self.run_to_convergence

        target_project_id: None | str | Unset
        if isinstance(self.target_project_id, Unset):
            target_project_id = UNSET
        elif isinstance(self.target_project_id, UUID):
            target_project_id = str(self.target_project_id)
        else:
            target_project_id = self.target_project_id

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "project_id": project_id,
            }
        )
        if apply_auto_merge is not UNSET:
            field_dict["apply_auto_merge"] = apply_auto_merge
        if contract_id is not UNSET:
            field_dict["contract_id"] = contract_id
        if discard_human_decisions is not UNSET:
            field_dict["discard_human_decisions"] = discard_human_decisions
        if entity_type_name is not UNSET:
            field_dict["entity_type_name"] = entity_type_name
        if link_relationship_type is not UNSET:
            field_dict["link_relationship_type"] = link_relationship_type
        if restart_confirmation is not UNSET:
            field_dict["restart_confirmation"] = restart_confirmation
        if restart_project_from_source is not UNSET:
            field_dict["restart_project_from_source"] = restart_project_from_source
        if run_to_convergence is not UNSET:
            field_dict["run_to_convergence"] = run_to_convergence
        if target_project_id is not UNSET:
            field_dict["target_project_id"] = target_project_id

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        project_id = UUID(d.pop("project_id"))

        apply_auto_merge = d.pop("apply_auto_merge", UNSET)

        def _parse_contract_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                contract_id_type_0 = UUID(data)

                return contract_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        contract_id = _parse_contract_id(d.pop("contract_id", UNSET))

        def _parse_discard_human_decisions(data: object) -> int | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(int | None | Unset, data)

        discard_human_decisions = _parse_discard_human_decisions(d.pop("discard_human_decisions", UNSET))

        def _parse_entity_type_name(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        entity_type_name = _parse_entity_type_name(d.pop("entity_type_name", UNSET))

        def _parse_link_relationship_type(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        link_relationship_type = _parse_link_relationship_type(d.pop("link_relationship_type", UNSET))

        def _parse_restart_confirmation(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        restart_confirmation = _parse_restart_confirmation(d.pop("restart_confirmation", UNSET))

        restart_project_from_source = d.pop("restart_project_from_source", UNSET)

        run_to_convergence = d.pop("run_to_convergence", UNSET)

        def _parse_target_project_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                target_project_id_type_0 = UUID(data)

                return target_project_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        target_project_id = _parse_target_project_id(d.pop("target_project_id", UNSET))

        entity_resolution_run_create = cls(
            project_id=project_id,
            apply_auto_merge=apply_auto_merge,
            contract_id=contract_id,
            discard_human_decisions=discard_human_decisions,
            entity_type_name=entity_type_name,
            link_relationship_type=link_relationship_type,
            restart_confirmation=restart_confirmation,
            restart_project_from_source=restart_project_from_source,
            run_to_convergence=run_to_convergence,
            target_project_id=target_project_id,
        )

        entity_resolution_run_create.additional_properties = d
        return entity_resolution_run_create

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
