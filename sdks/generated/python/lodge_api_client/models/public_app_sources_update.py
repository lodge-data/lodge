from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar
from uuid import UUID

from attrs import define as _attrs_define

T = TypeVar("T", bound="PublicAppSourcesUpdate")


@_attrs_define
class PublicAppSourcesUpdate:
    """The complete list of source projects. A project left out is removed.

    Attributes:
        source_project_ids (list[UUID]):
    """

    source_project_ids: list[UUID]

    def to_dict(self) -> dict[str, Any]:
        source_project_ids = []
        for source_project_ids_item_data in self.source_project_ids:
            source_project_ids_item = str(source_project_ids_item_data)
            source_project_ids.append(source_project_ids_item)

        field_dict: dict[str, Any] = {}

        field_dict.update(
            {
                "source_project_ids": source_project_ids,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        source_project_ids = []
        _source_project_ids = d.pop("source_project_ids")
        for source_project_ids_item_data in _source_project_ids:
            source_project_ids_item = UUID(source_project_ids_item_data)

            source_project_ids.append(source_project_ids_item)

        public_app_sources_update = cls(
            source_project_ids=source_project_ids,
        )

        return public_app_sources_update
