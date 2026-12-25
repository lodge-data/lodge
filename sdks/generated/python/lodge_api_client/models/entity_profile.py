from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.entity_profile_properties import EntityProfileProperties
    from ..models.entity_profile_source_writeback_item import EntityProfileSourceWritebackItem
    from ..models.entity_write_hint import EntityWriteHint
    from ..models.entity_write_storage import EntityWriteStorage
    from ..models.profile_claim_group import ProfileClaimGroup
    from ..models.profile_freshness import ProfileFreshness
    from ..models.profile_generated_fields import ProfileGeneratedFields
    from ..models.profile_provenance_summary import ProfileProvenanceSummary
    from ..models.profile_source_counts import ProfileSourceCounts
    from ..models.profile_user_edits import ProfileUserEdits


T = TypeVar("T", bound="EntityProfile")


@_attrs_define
class EntityProfile:
    """The materialized, user-editable profile of one entity.

    Attributes:
        claim_groups (list[ProfileClaimGroup]):
        conflicts (list[ProfileClaimGroup]): Claim groups with conflicting values.
        display_name (str):
        entity_id (UUID):
        freshness (ProfileFreshness):
        generated_fields (ProfileGeneratedFields): What the materializer produced before any user edits.
        id (UUID):
        projection_run_id (None | UUID):
        properties (EntityProfileProperties): Caller-defined values. Properties the viewer cannot read are absent.
        provenance_summary (ProfileProvenanceSummary):
        source_counts (ProfileSourceCounts):
        summary (None | str): "" when it would reveal a redacted value.
        user_edits (ProfileUserEdits):
        hints (list[EntityWriteHint] | Unset): Advisory. Empty in a bulk edit's per-item profile: relationship hints are
            in the batch `hints`.
        source_writeback (list[EntityProfileSourceWritebackItem] | Unset): What happened to the source cells the edited
            values were read from, one item per property and mapping: status written, overwritten, unchanged, or not_written
            (kept in Lodge, listed for a retry), with the reason and where the cell is.
        stored (EntityWriteStorage | None | Unset): What this edit stored where.
    """

    claim_groups: list[ProfileClaimGroup]
    conflicts: list[ProfileClaimGroup]
    display_name: str
    entity_id: UUID
    freshness: ProfileFreshness
    generated_fields: ProfileGeneratedFields
    id: UUID
    projection_run_id: None | UUID
    properties: EntityProfileProperties
    provenance_summary: ProfileProvenanceSummary
    source_counts: ProfileSourceCounts
    summary: None | str
    user_edits: ProfileUserEdits
    hints: list[EntityWriteHint] | Unset = UNSET
    source_writeback: list[EntityProfileSourceWritebackItem] | Unset = UNSET
    stored: EntityWriteStorage | None | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.entity_write_storage import EntityWriteStorage  # noqa: PLC0415

        claim_groups = []
        for claim_groups_item_data in self.claim_groups:
            claim_groups_item = claim_groups_item_data.to_dict()
            claim_groups.append(claim_groups_item)

        conflicts = []
        for conflicts_item_data in self.conflicts:
            conflicts_item = conflicts_item_data.to_dict()
            conflicts.append(conflicts_item)

        display_name = self.display_name

        entity_id = str(self.entity_id)

        freshness = self.freshness.to_dict()

        generated_fields = self.generated_fields.to_dict()

        id = str(self.id)

        projection_run_id: None | str
        if isinstance(self.projection_run_id, UUID):
            projection_run_id = str(self.projection_run_id)
        else:
            projection_run_id = self.projection_run_id

        properties = self.properties.to_dict()

        provenance_summary = self.provenance_summary.to_dict()

        source_counts = self.source_counts.to_dict()

        summary: None | str
        summary = self.summary

        user_edits = self.user_edits.to_dict()

        hints: list[dict[str, Any]] | Unset = UNSET
        if not isinstance(self.hints, Unset):
            hints = []
            for hints_item_data in self.hints:
                hints_item = hints_item_data.to_dict()
                hints.append(hints_item)

        source_writeback: list[dict[str, Any]] | Unset = UNSET
        if not isinstance(self.source_writeback, Unset):
            source_writeback = []
            for source_writeback_item_data in self.source_writeback:
                source_writeback_item = source_writeback_item_data.to_dict()
                source_writeback.append(source_writeback_item)

        stored: dict[str, Any] | None | Unset
        if isinstance(self.stored, Unset):
            stored = UNSET
        elif isinstance(self.stored, EntityWriteStorage):
            stored = self.stored.to_dict()
        else:
            stored = self.stored

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "claim_groups": claim_groups,
                "conflicts": conflicts,
                "display_name": display_name,
                "entity_id": entity_id,
                "freshness": freshness,
                "generated_fields": generated_fields,
                "id": id,
                "projection_run_id": projection_run_id,
                "properties": properties,
                "provenance_summary": provenance_summary,
                "source_counts": source_counts,
                "summary": summary,
                "user_edits": user_edits,
            }
        )
        if hints is not UNSET:
            field_dict["hints"] = hints
        if source_writeback is not UNSET:
            field_dict["source_writeback"] = source_writeback
        if stored is not UNSET:
            field_dict["stored"] = stored

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.entity_profile_properties import EntityProfileProperties  # noqa: PLC0415
        from ..models.entity_profile_source_writeback_item import EntityProfileSourceWritebackItem  # noqa: PLC0415
        from ..models.entity_write_hint import EntityWriteHint  # noqa: PLC0415
        from ..models.entity_write_storage import EntityWriteStorage  # noqa: PLC0415
        from ..models.profile_claim_group import ProfileClaimGroup  # noqa: PLC0415
        from ..models.profile_freshness import ProfileFreshness  # noqa: PLC0415
        from ..models.profile_generated_fields import ProfileGeneratedFields  # noqa: PLC0415
        from ..models.profile_provenance_summary import ProfileProvenanceSummary  # noqa: PLC0415
        from ..models.profile_source_counts import ProfileSourceCounts  # noqa: PLC0415
        from ..models.profile_user_edits import ProfileUserEdits  # noqa: PLC0415

        d = dict(src_dict)
        claim_groups = []
        _claim_groups = d.pop("claim_groups")
        for claim_groups_item_data in _claim_groups:
            claim_groups_item = ProfileClaimGroup.from_dict(claim_groups_item_data)

            claim_groups.append(claim_groups_item)

        conflicts = []
        _conflicts = d.pop("conflicts")
        for conflicts_item_data in _conflicts:
            conflicts_item = ProfileClaimGroup.from_dict(conflicts_item_data)

            conflicts.append(conflicts_item)

        display_name = d.pop("display_name")

        entity_id = UUID(d.pop("entity_id"))

        freshness = ProfileFreshness.from_dict(d.pop("freshness"))

        generated_fields = ProfileGeneratedFields.from_dict(d.pop("generated_fields"))

        id = UUID(d.pop("id"))

        def _parse_projection_run_id(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                projection_run_id_type_0 = UUID(data)

                return projection_run_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        projection_run_id = _parse_projection_run_id(d.pop("projection_run_id"))

        properties = EntityProfileProperties.from_dict(d.pop("properties"))

        provenance_summary = ProfileProvenanceSummary.from_dict(d.pop("provenance_summary"))

        source_counts = ProfileSourceCounts.from_dict(d.pop("source_counts"))

        def _parse_summary(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        summary = _parse_summary(d.pop("summary"))

        user_edits = ProfileUserEdits.from_dict(d.pop("user_edits"))

        _hints = d.pop("hints", UNSET)
        hints: list[EntityWriteHint] | Unset = UNSET
        if _hints is not UNSET:
            hints = []
            for hints_item_data in _hints:
                hints_item = EntityWriteHint.from_dict(hints_item_data)

                hints.append(hints_item)

        _source_writeback = d.pop("source_writeback", UNSET)
        source_writeback: list[EntityProfileSourceWritebackItem] | Unset = UNSET
        if _source_writeback is not UNSET:
            source_writeback = []
            for source_writeback_item_data in _source_writeback:
                source_writeback_item = EntityProfileSourceWritebackItem.from_dict(source_writeback_item_data)

                source_writeback.append(source_writeback_item)

        def _parse_stored(data: object) -> EntityWriteStorage | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                stored_type_0 = EntityWriteStorage.from_dict(data)

                return stored_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(EntityWriteStorage | None | Unset, data)

        stored = _parse_stored(d.pop("stored", UNSET))

        entity_profile = cls(
            claim_groups=claim_groups,
            conflicts=conflicts,
            display_name=display_name,
            entity_id=entity_id,
            freshness=freshness,
            generated_fields=generated_fields,
            id=id,
            projection_run_id=projection_run_id,
            properties=properties,
            provenance_summary=provenance_summary,
            source_counts=source_counts,
            summary=summary,
            user_edits=user_edits,
            hints=hints,
            source_writeback=source_writeback,
            stored=stored,
        )

        entity_profile.additional_properties = d
        return entity_profile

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
