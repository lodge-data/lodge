from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

if TYPE_CHECKING:
    from ..models.entity_merge_history_read_keeper_entity_snapshot_after import (
        EntityMergeHistoryReadKeeperEntitySnapshotAfter,
    )
    from ..models.entity_merge_history_read_keeper_entity_snapshot_before import (
        EntityMergeHistoryReadKeeperEntitySnapshotBefore,
    )
    from ..models.entity_merge_history_read_profile_rebase_summary import EntityMergeHistoryReadProfileRebaseSummary
    from ..models.entity_merge_history_read_relationship_rebase_summary import (
        EntityMergeHistoryReadRelationshipRebaseSummary,
    )
    from ..models.entity_merge_history_read_retired_entity_snapshot_before import (
        EntityMergeHistoryReadRetiredEntitySnapshotBefore,
    )


T = TypeVar("T", bound="EntityMergeHistoryRead")


@_attrs_define
class EntityMergeHistoryRead:
    """
    Attributes:
        created_at (datetime.datetime):
        decision_id (UUID):
        entity_type_name (str):
        id (UUID):
        keeper_entity_id (UUID):
        keeper_entity_snapshot_after (EntityMergeHistoryReadKeeperEntitySnapshotAfter):
        keeper_entity_snapshot_before (EntityMergeHistoryReadKeeperEntitySnapshotBefore):
        merged_at (datetime.datetime):
        merged_by (None | UUID):
        profile_rebase_summary (EntityMergeHistoryReadProfileRebaseSummary):
        project_id (UUID):
        relationship_rebase_summary (EntityMergeHistoryReadRelationshipRebaseSummary):
        retired_entity_id (UUID):
        retired_entity_snapshot_before (EntityMergeHistoryReadRetiredEntitySnapshotBefore):
        tenant_id (None | UUID):
        updated_at (datetime.datetime):
    """

    created_at: datetime.datetime
    decision_id: UUID
    entity_type_name: str
    id: UUID
    keeper_entity_id: UUID
    keeper_entity_snapshot_after: EntityMergeHistoryReadKeeperEntitySnapshotAfter
    keeper_entity_snapshot_before: EntityMergeHistoryReadKeeperEntitySnapshotBefore
    merged_at: datetime.datetime
    merged_by: None | UUID
    profile_rebase_summary: EntityMergeHistoryReadProfileRebaseSummary
    project_id: UUID
    relationship_rebase_summary: EntityMergeHistoryReadRelationshipRebaseSummary
    retired_entity_id: UUID
    retired_entity_snapshot_before: EntityMergeHistoryReadRetiredEntitySnapshotBefore
    tenant_id: None | UUID
    updated_at: datetime.datetime
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        created_at = self.created_at.isoformat()

        decision_id = str(self.decision_id)

        entity_type_name = self.entity_type_name

        id = str(self.id)

        keeper_entity_id = str(self.keeper_entity_id)

        keeper_entity_snapshot_after = self.keeper_entity_snapshot_after.to_dict()

        keeper_entity_snapshot_before = self.keeper_entity_snapshot_before.to_dict()

        merged_at = self.merged_at.isoformat()

        merged_by: None | str
        if isinstance(self.merged_by, UUID):
            merged_by = str(self.merged_by)
        else:
            merged_by = self.merged_by

        profile_rebase_summary = self.profile_rebase_summary.to_dict()

        project_id = str(self.project_id)

        relationship_rebase_summary = self.relationship_rebase_summary.to_dict()

        retired_entity_id = str(self.retired_entity_id)

        retired_entity_snapshot_before = self.retired_entity_snapshot_before.to_dict()

        tenant_id: None | str
        if isinstance(self.tenant_id, UUID):
            tenant_id = str(self.tenant_id)
        else:
            tenant_id = self.tenant_id

        updated_at = self.updated_at.isoformat()

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "created_at": created_at,
                "decision_id": decision_id,
                "entity_type_name": entity_type_name,
                "id": id,
                "keeper_entity_id": keeper_entity_id,
                "keeper_entity_snapshot_after": keeper_entity_snapshot_after,
                "keeper_entity_snapshot_before": keeper_entity_snapshot_before,
                "merged_at": merged_at,
                "merged_by": merged_by,
                "profile_rebase_summary": profile_rebase_summary,
                "project_id": project_id,
                "relationship_rebase_summary": relationship_rebase_summary,
                "retired_entity_id": retired_entity_id,
                "retired_entity_snapshot_before": retired_entity_snapshot_before,
                "tenant_id": tenant_id,
                "updated_at": updated_at,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.entity_merge_history_read_keeper_entity_snapshot_after import (
            EntityMergeHistoryReadKeeperEntitySnapshotAfter,  # noqa: PLC0415
        )
        from ..models.entity_merge_history_read_keeper_entity_snapshot_before import (
            EntityMergeHistoryReadKeeperEntitySnapshotBefore,  # noqa: PLC0415
        )
        from ..models.entity_merge_history_read_profile_rebase_summary import EntityMergeHistoryReadProfileRebaseSummary  # noqa: PLC0415
        from ..models.entity_merge_history_read_relationship_rebase_summary import (
            EntityMergeHistoryReadRelationshipRebaseSummary,  # noqa: PLC0415
        )
        from ..models.entity_merge_history_read_retired_entity_snapshot_before import (
            EntityMergeHistoryReadRetiredEntitySnapshotBefore,  # noqa: PLC0415
        )

        d = dict(src_dict)
        created_at = datetime.datetime.fromisoformat(d.pop("created_at"))

        decision_id = UUID(d.pop("decision_id"))

        entity_type_name = d.pop("entity_type_name")

        id = UUID(d.pop("id"))

        keeper_entity_id = UUID(d.pop("keeper_entity_id"))

        keeper_entity_snapshot_after = EntityMergeHistoryReadKeeperEntitySnapshotAfter.from_dict(
            d.pop("keeper_entity_snapshot_after")
        )

        keeper_entity_snapshot_before = EntityMergeHistoryReadKeeperEntitySnapshotBefore.from_dict(
            d.pop("keeper_entity_snapshot_before")
        )

        merged_at = datetime.datetime.fromisoformat(d.pop("merged_at"))

        def _parse_merged_by(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                merged_by_type_0 = UUID(data)

                return merged_by_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        merged_by = _parse_merged_by(d.pop("merged_by"))

        profile_rebase_summary = EntityMergeHistoryReadProfileRebaseSummary.from_dict(d.pop("profile_rebase_summary"))

        project_id = UUID(d.pop("project_id"))

        relationship_rebase_summary = EntityMergeHistoryReadRelationshipRebaseSummary.from_dict(
            d.pop("relationship_rebase_summary")
        )

        retired_entity_id = UUID(d.pop("retired_entity_id"))

        retired_entity_snapshot_before = EntityMergeHistoryReadRetiredEntitySnapshotBefore.from_dict(
            d.pop("retired_entity_snapshot_before")
        )

        def _parse_tenant_id(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                tenant_id_type_0 = UUID(data)

                return tenant_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        tenant_id = _parse_tenant_id(d.pop("tenant_id"))

        updated_at = datetime.datetime.fromisoformat(d.pop("updated_at"))

        entity_merge_history_read = cls(
            created_at=created_at,
            decision_id=decision_id,
            entity_type_name=entity_type_name,
            id=id,
            keeper_entity_id=keeper_entity_id,
            keeper_entity_snapshot_after=keeper_entity_snapshot_after,
            keeper_entity_snapshot_before=keeper_entity_snapshot_before,
            merged_at=merged_at,
            merged_by=merged_by,
            profile_rebase_summary=profile_rebase_summary,
            project_id=project_id,
            relationship_rebase_summary=relationship_rebase_summary,
            retired_entity_id=retired_entity_id,
            retired_entity_snapshot_before=retired_entity_snapshot_before,
            tenant_id=tenant_id,
            updated_at=updated_at,
        )

        entity_merge_history_read.additional_properties = d
        return entity_merge_history_read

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
