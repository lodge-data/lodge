from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.entity_profile import EntityProfile
    from ..models.entity_timeseries_snapshot import EntityTimeseriesSnapshot
    from ..models.entity_write_hint import EntityWriteHint
    from ..models.entity_write_result_properties_type_0 import EntityWriteResultPropertiesType0
    from ..models.entity_write_storage import EntityWriteStorage
    from ..models.relationship_summary_row import RelationshipSummaryRow
    from ..models.relationship_window import RelationshipWindow


T = TypeVar("T", bound="EntityWriteResult")


@_attrs_define
class EntityWriteResult:
    """``create_entity``: the rendered entity and whether this call created it.

    Attributes:
        canonical_name (None | str): Canonical entity name.
        created (bool): false when `identifiers` matched an existing entity, returned unchanged.
        entity_type (str):
        id (UUID):
        mention_count (int):
        aliases (list[str] | None | Unset):
        avatar_url (None | str | Unset):
        context_summary (None | str | Unset):
        created_at (datetime.datetime | None | Unset): When the record was created.
        hints (list[EntityWriteHint] | Unset):
        merged_record_count (int | None | Unset): Records merged into this entity, counting itself.
        profile (EntityProfile | None | Unset):
        properties (EntityWriteResultPropertiesType0 | None | Unset): Caller-defined values. Properties the viewer
            cannot read are absent.
        relationships (list[RelationshipSummaryRow] | None | Unset): Only when the query asked for relationships.
        relationships_window (None | RelationshipWindow | Unset):
        source_documents (list[None | str] | None | Unset):
        stored (EntityWriteStorage | None | Unset): What this call stored where. Absent when `identifiers` matched.
        timeseries_snapshot (EntityTimeseriesSnapshot | None | Unset): Only when the query asked for a snapshot.
        updated_at (datetime.datetime | None | Unset): When the record last changed. Order the page by it to poll for
            changes.
    """

    canonical_name: None | str
    created: bool
    entity_type: str
    id: UUID
    mention_count: int
    aliases: list[str] | None | Unset = UNSET
    avatar_url: None | str | Unset = UNSET
    context_summary: None | str | Unset = UNSET
    created_at: datetime.datetime | None | Unset = UNSET
    hints: list[EntityWriteHint] | Unset = UNSET
    merged_record_count: int | None | Unset = UNSET
    profile: EntityProfile | None | Unset = UNSET
    properties: EntityWriteResultPropertiesType0 | None | Unset = UNSET
    relationships: list[RelationshipSummaryRow] | None | Unset = UNSET
    relationships_window: None | RelationshipWindow | Unset = UNSET
    source_documents: list[None | str] | None | Unset = UNSET
    stored: EntityWriteStorage | None | Unset = UNSET
    timeseries_snapshot: EntityTimeseriesSnapshot | None | Unset = UNSET
    updated_at: datetime.datetime | None | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.entity_profile import EntityProfile  # noqa: PLC0415
        from ..models.entity_timeseries_snapshot import EntityTimeseriesSnapshot  # noqa: PLC0415
        from ..models.entity_write_result_properties_type_0 import EntityWriteResultPropertiesType0  # noqa: PLC0415
        from ..models.entity_write_storage import EntityWriteStorage  # noqa: PLC0415
        from ..models.relationship_window import RelationshipWindow  # noqa: PLC0415

        canonical_name: None | str
        canonical_name = self.canonical_name

        created = self.created

        entity_type = self.entity_type

        id = str(self.id)

        mention_count = self.mention_count

        aliases: list[str] | None | Unset
        if isinstance(self.aliases, Unset):
            aliases = UNSET
        elif isinstance(self.aliases, list):
            aliases = self.aliases

        else:
            aliases = self.aliases

        avatar_url: None | str | Unset
        if isinstance(self.avatar_url, Unset):
            avatar_url = UNSET
        else:
            avatar_url = self.avatar_url

        context_summary: None | str | Unset
        if isinstance(self.context_summary, Unset):
            context_summary = UNSET
        else:
            context_summary = self.context_summary

        created_at: None | str | Unset
        if isinstance(self.created_at, Unset):
            created_at = UNSET
        elif isinstance(self.created_at, datetime.datetime):
            created_at = self.created_at.isoformat()
        else:
            created_at = self.created_at

        hints: list[dict[str, Any]] | Unset = UNSET
        if not isinstance(self.hints, Unset):
            hints = []
            for hints_item_data in self.hints:
                hints_item = hints_item_data.to_dict()
                hints.append(hints_item)

        merged_record_count: int | None | Unset
        if isinstance(self.merged_record_count, Unset):
            merged_record_count = UNSET
        else:
            merged_record_count = self.merged_record_count

        profile: dict[str, Any] | None | Unset
        if isinstance(self.profile, Unset):
            profile = UNSET
        elif isinstance(self.profile, EntityProfile):
            profile = self.profile.to_dict()
        else:
            profile = self.profile

        properties: dict[str, Any] | None | Unset
        if isinstance(self.properties, Unset):
            properties = UNSET
        elif isinstance(self.properties, EntityWriteResultPropertiesType0):
            properties = self.properties.to_dict()
        else:
            properties = self.properties

        relationships: list[dict[str, Any]] | None | Unset
        if isinstance(self.relationships, Unset):
            relationships = UNSET
        elif isinstance(self.relationships, list):
            relationships = []
            for relationships_type_0_item_data in self.relationships:
                relationships_type_0_item = relationships_type_0_item_data.to_dict()
                relationships.append(relationships_type_0_item)

        else:
            relationships = self.relationships

        relationships_window: dict[str, Any] | None | Unset
        if isinstance(self.relationships_window, Unset):
            relationships_window = UNSET
        elif isinstance(self.relationships_window, RelationshipWindow):
            relationships_window = self.relationships_window.to_dict()
        else:
            relationships_window = self.relationships_window

        source_documents: list[None | str] | None | Unset
        if isinstance(self.source_documents, Unset):
            source_documents = UNSET
        elif isinstance(self.source_documents, list):
            source_documents = []
            for source_documents_type_0_item_data in self.source_documents:
                source_documents_type_0_item: None | str
                source_documents_type_0_item = source_documents_type_0_item_data
                source_documents.append(source_documents_type_0_item)

        else:
            source_documents = self.source_documents

        stored: dict[str, Any] | None | Unset
        if isinstance(self.stored, Unset):
            stored = UNSET
        elif isinstance(self.stored, EntityWriteStorage):
            stored = self.stored.to_dict()
        else:
            stored = self.stored

        timeseries_snapshot: dict[str, Any] | None | Unset
        if isinstance(self.timeseries_snapshot, Unset):
            timeseries_snapshot = UNSET
        elif isinstance(self.timeseries_snapshot, EntityTimeseriesSnapshot):
            timeseries_snapshot = self.timeseries_snapshot.to_dict()
        else:
            timeseries_snapshot = self.timeseries_snapshot

        updated_at: None | str | Unset
        if isinstance(self.updated_at, Unset):
            updated_at = UNSET
        elif isinstance(self.updated_at, datetime.datetime):
            updated_at = self.updated_at.isoformat()
        else:
            updated_at = self.updated_at

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "canonical_name": canonical_name,
                "created": created,
                "entity_type": entity_type,
                "id": id,
                "mention_count": mention_count,
            }
        )
        if aliases is not UNSET:
            field_dict["aliases"] = aliases
        if avatar_url is not UNSET:
            field_dict["avatar_url"] = avatar_url
        if context_summary is not UNSET:
            field_dict["context_summary"] = context_summary
        if created_at is not UNSET:
            field_dict["created_at"] = created_at
        if hints is not UNSET:
            field_dict["hints"] = hints
        if merged_record_count is not UNSET:
            field_dict["merged_record_count"] = merged_record_count
        if profile is not UNSET:
            field_dict["profile"] = profile
        if properties is not UNSET:
            field_dict["properties"] = properties
        if relationships is not UNSET:
            field_dict["relationships"] = relationships
        if relationships_window is not UNSET:
            field_dict["relationships_window"] = relationships_window
        if source_documents is not UNSET:
            field_dict["source_documents"] = source_documents
        if stored is not UNSET:
            field_dict["stored"] = stored
        if timeseries_snapshot is not UNSET:
            field_dict["timeseries_snapshot"] = timeseries_snapshot
        if updated_at is not UNSET:
            field_dict["updated_at"] = updated_at

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.entity_profile import EntityProfile  # noqa: PLC0415
        from ..models.entity_timeseries_snapshot import EntityTimeseriesSnapshot  # noqa: PLC0415
        from ..models.entity_write_hint import EntityWriteHint  # noqa: PLC0415
        from ..models.entity_write_result_properties_type_0 import EntityWriteResultPropertiesType0  # noqa: PLC0415
        from ..models.entity_write_storage import EntityWriteStorage  # noqa: PLC0415
        from ..models.relationship_summary_row import RelationshipSummaryRow  # noqa: PLC0415
        from ..models.relationship_window import RelationshipWindow  # noqa: PLC0415

        d = dict(src_dict)

        def _parse_canonical_name(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        canonical_name = _parse_canonical_name(d.pop("canonical_name"))

        created = d.pop("created")

        entity_type = d.pop("entity_type")

        id = UUID(d.pop("id"))

        mention_count = d.pop("mention_count")

        def _parse_aliases(data: object) -> list[str] | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, list):
                    raise TypeError()
                aliases_type_0 = cast(list[str], data)

                return aliases_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[str] | None | Unset, data)

        aliases = _parse_aliases(d.pop("aliases", UNSET))

        def _parse_avatar_url(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        avatar_url = _parse_avatar_url(d.pop("avatar_url", UNSET))

        def _parse_context_summary(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        context_summary = _parse_context_summary(d.pop("context_summary", UNSET))

        def _parse_created_at(data: object) -> datetime.datetime | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                created_at_type_0 = datetime.datetime.fromisoformat(data)

                return created_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None | Unset, data)

        created_at = _parse_created_at(d.pop("created_at", UNSET))

        _hints = d.pop("hints", UNSET)
        hints: list[EntityWriteHint] | Unset = UNSET
        if _hints is not UNSET:
            hints = []
            for hints_item_data in _hints:
                hints_item = EntityWriteHint.from_dict(hints_item_data)

                hints.append(hints_item)

        def _parse_merged_record_count(data: object) -> int | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(int | None | Unset, data)

        merged_record_count = _parse_merged_record_count(d.pop("merged_record_count", UNSET))

        def _parse_profile(data: object) -> EntityProfile | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                profile_type_0 = EntityProfile.from_dict(data)

                return profile_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(EntityProfile | None | Unset, data)

        profile = _parse_profile(d.pop("profile", UNSET))

        def _parse_properties(data: object) -> EntityWriteResultPropertiesType0 | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                properties_type_0 = EntityWriteResultPropertiesType0.from_dict(data)

                return properties_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(EntityWriteResultPropertiesType0 | None | Unset, data)

        properties = _parse_properties(d.pop("properties", UNSET))

        def _parse_relationships(data: object) -> list[RelationshipSummaryRow] | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, list):
                    raise TypeError()
                relationships_type_0 = []
                _relationships_type_0 = data
                for relationships_type_0_item_data in _relationships_type_0:
                    relationships_type_0_item = RelationshipSummaryRow.from_dict(relationships_type_0_item_data)

                    relationships_type_0.append(relationships_type_0_item)

                return relationships_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[RelationshipSummaryRow] | None | Unset, data)

        relationships = _parse_relationships(d.pop("relationships", UNSET))

        def _parse_relationships_window(data: object) -> None | RelationshipWindow | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                relationships_window_type_0 = RelationshipWindow.from_dict(data)

                return relationships_window_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | RelationshipWindow | Unset, data)

        relationships_window = _parse_relationships_window(d.pop("relationships_window", UNSET))

        def _parse_source_documents(data: object) -> list[None | str] | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, list):
                    raise TypeError()
                source_documents_type_0 = []
                _source_documents_type_0 = data
                for source_documents_type_0_item_data in _source_documents_type_0:

                    def _parse_source_documents_type_0_item(data: object) -> None | str:
                        if data is None:
                            return data
                        return cast(None | str, data)

                    source_documents_type_0_item = _parse_source_documents_type_0_item(
                        source_documents_type_0_item_data
                    )

                    source_documents_type_0.append(source_documents_type_0_item)

                return source_documents_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[None | str] | None | Unset, data)

        source_documents = _parse_source_documents(d.pop("source_documents", UNSET))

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

        def _parse_timeseries_snapshot(data: object) -> EntityTimeseriesSnapshot | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                timeseries_snapshot_type_0 = EntityTimeseriesSnapshot.from_dict(data)

                return timeseries_snapshot_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(EntityTimeseriesSnapshot | None | Unset, data)

        timeseries_snapshot = _parse_timeseries_snapshot(d.pop("timeseries_snapshot", UNSET))

        def _parse_updated_at(data: object) -> datetime.datetime | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                updated_at_type_0 = datetime.datetime.fromisoformat(data)

                return updated_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None | Unset, data)

        updated_at = _parse_updated_at(d.pop("updated_at", UNSET))

        entity_write_result = cls(
            canonical_name=canonical_name,
            created=created,
            entity_type=entity_type,
            id=id,
            mention_count=mention_count,
            aliases=aliases,
            avatar_url=avatar_url,
            context_summary=context_summary,
            created_at=created_at,
            hints=hints,
            merged_record_count=merged_record_count,
            profile=profile,
            properties=properties,
            relationships=relationships,
            relationships_window=relationships_window,
            source_documents=source_documents,
            stored=stored,
            timeseries_snapshot=timeseries_snapshot,
            updated_at=updated_at,
        )

        entity_write_result.additional_properties = d
        return entity_write_result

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
