from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar
from uuid import UUID

from attrs import define as _attrs_define

from ..types import UNSET, Unset

T = TypeVar("T", bound="AmbiguousLinkRetractionBody")


@_attrs_define
class AmbiguousLinkRetractionBody:
    """
    Attributes:
        link_relationship_type (str): The declared link type the cross-project runs wrote.
        project_id (UUID): The project that owns the links (the source).
        target_project_id (UUID): The project the links point into.
        dry_run (bool | Unset): List the links that would be retracted without changing anything. Default: True.
    """

    link_relationship_type: str
    project_id: UUID
    target_project_id: UUID
    dry_run: bool | Unset = True

    def to_dict(self) -> dict[str, Any]:
        link_relationship_type = self.link_relationship_type

        project_id = str(self.project_id)

        target_project_id = str(self.target_project_id)

        dry_run = self.dry_run

        field_dict: dict[str, Any] = {}

        field_dict.update(
            {
                "link_relationship_type": link_relationship_type,
                "project_id": project_id,
                "target_project_id": target_project_id,
            }
        )
        if dry_run is not UNSET:
            field_dict["dry_run"] = dry_run

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        link_relationship_type = d.pop("link_relationship_type")

        project_id = UUID(d.pop("project_id"))

        target_project_id = UUID(d.pop("target_project_id"))

        dry_run = d.pop("dry_run", UNSET)

        ambiguous_link_retraction_body = cls(
            link_relationship_type=link_relationship_type,
            project_id=project_id,
            target_project_id=target_project_id,
            dry_run=dry_run,
        )

        return ambiguous_link_retraction_body
