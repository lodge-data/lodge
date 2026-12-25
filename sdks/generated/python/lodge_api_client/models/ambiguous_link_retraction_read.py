from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

if TYPE_CHECKING:
    from ..models.retracted_link import RetractedLink


T = TypeVar("T", bound="AmbiguousLinkRetractionRead")


@_attrs_define
class AmbiguousLinkRetractionRead:
    """
    Attributes:
        dry_run (bool):
        link_count (int): Links removed, or that would be on a dry run.
        link_relationship_type (str):
        project_branch_id (None | UUID):
        project_id (UUID):
        retractions (list[RetractedLink]): Every retracted pair; reopened as a proposed review decision when applied.
        source_count (int): Source records with at least one retracted link.
        target_project_id (UUID):
    """

    dry_run: bool
    link_count: int
    link_relationship_type: str
    project_branch_id: None | UUID
    project_id: UUID
    retractions: list[RetractedLink]
    source_count: int
    target_project_id: UUID
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        dry_run = self.dry_run

        link_count = self.link_count

        link_relationship_type = self.link_relationship_type

        project_branch_id: None | str
        if isinstance(self.project_branch_id, UUID):
            project_branch_id = str(self.project_branch_id)
        else:
            project_branch_id = self.project_branch_id

        project_id = str(self.project_id)

        retractions = []
        for retractions_item_data in self.retractions:
            retractions_item = retractions_item_data.to_dict()
            retractions.append(retractions_item)

        source_count = self.source_count

        target_project_id = str(self.target_project_id)

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "dry_run": dry_run,
                "link_count": link_count,
                "link_relationship_type": link_relationship_type,
                "project_branch_id": project_branch_id,
                "project_id": project_id,
                "retractions": retractions,
                "source_count": source_count,
                "target_project_id": target_project_id,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.retracted_link import RetractedLink  # noqa: PLC0415

        d = dict(src_dict)
        dry_run = d.pop("dry_run")

        link_count = d.pop("link_count")

        link_relationship_type = d.pop("link_relationship_type")

        def _parse_project_branch_id(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                project_branch_id_type_0 = UUID(data)

                return project_branch_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        project_branch_id = _parse_project_branch_id(d.pop("project_branch_id"))

        project_id = UUID(d.pop("project_id"))

        retractions = []
        _retractions = d.pop("retractions")
        for retractions_item_data in _retractions:
            retractions_item = RetractedLink.from_dict(retractions_item_data)

            retractions.append(retractions_item)

        source_count = d.pop("source_count")

        target_project_id = UUID(d.pop("target_project_id"))

        ambiguous_link_retraction_read = cls(
            dry_run=dry_run,
            link_count=link_count,
            link_relationship_type=link_relationship_type,
            project_branch_id=project_branch_id,
            project_id=project_id,
            retractions=retractions,
            source_count=source_count,
            target_project_id=target_project_id,
        )

        ambiguous_link_retraction_read.additional_properties = d
        return ambiguous_link_retraction_read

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
