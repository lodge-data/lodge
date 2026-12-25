from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.asset_kind import AssetKind
from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.asset_live_attachment import AssetLiveAttachment
    from ..models.asset_ref_label import AssetRefLabel
    from ..models.asset_tag_view import AssetTagView
    from ..models.asset_thumbnail_hint import AssetThumbnailHint


T = TypeVar("T", bound="AssetDescriptor")


@_attrs_define
class AssetDescriptor:
    """Normalized view of an asset across every registered kind.

    ``size_metric``, ``owner_id``, and ``source_ref`` are optional
    because some asset kinds don't carry a meaningful value for them
    (for example, entities have no owner beyond project ownership).

        Attributes:
            created_at (datetime.datetime):
            id (UUID):
            kind (AssetKind): Canonical discriminator for every addressable asset type.

                The string values are the stable identifiers used in polymorphic
                columns, API payloads, and URLs. Never rename a value — add a new
                member and migrate.
            name (str):
            project_id (None | UUID):
            tenant_id (None | UUID):
            updated_at (datetime.datetime):
            archived_at (datetime.datetime | None | Unset):
            avatar_url (None | str | Unset):
            entity_type (None | str | Unset):
            entity_type_color (None | str | Unset):
            entity_type_icon (None | str | Unset):
            last_materialized_at (datetime.datetime | None | Unset):
            live (AssetLiveAttachment | None | Unset):
            merged_record_count (int | None | Unset):
            owner_id (None | Unset | UUID):
            quality_status (str | Unset):  Default: 'no_rules'.
            screenshot_captured_at (datetime.datetime | None | Unset):
            screenshot_url (None | str | Unset):
            size_metric (int | None | Unset):
            source_ref (None | Unset | UUID):
            staleness (None | str | Unset):
            staleness_pending_on (AssetRefLabel | None | Unset):
            tags (list[AssetTagView] | Unset):
            thumbnail (AssetThumbnailHint | None | Unset):
    """

    created_at: datetime.datetime
    id: UUID
    kind: AssetKind
    name: str
    project_id: None | UUID
    tenant_id: None | UUID
    updated_at: datetime.datetime
    archived_at: datetime.datetime | None | Unset = UNSET
    avatar_url: None | str | Unset = UNSET
    entity_type: None | str | Unset = UNSET
    entity_type_color: None | str | Unset = UNSET
    entity_type_icon: None | str | Unset = UNSET
    last_materialized_at: datetime.datetime | None | Unset = UNSET
    live: AssetLiveAttachment | None | Unset = UNSET
    merged_record_count: int | None | Unset = UNSET
    owner_id: None | Unset | UUID = UNSET
    quality_status: str | Unset = "no_rules"
    screenshot_captured_at: datetime.datetime | None | Unset = UNSET
    screenshot_url: None | str | Unset = UNSET
    size_metric: int | None | Unset = UNSET
    source_ref: None | Unset | UUID = UNSET
    staleness: None | str | Unset = UNSET
    staleness_pending_on: AssetRefLabel | None | Unset = UNSET
    tags: list[AssetTagView] | Unset = UNSET
    thumbnail: AssetThumbnailHint | None | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.asset_live_attachment import AssetLiveAttachment  # noqa: PLC0415
        from ..models.asset_ref_label import AssetRefLabel  # noqa: PLC0415
        from ..models.asset_thumbnail_hint import AssetThumbnailHint  # noqa: PLC0415

        created_at = self.created_at.isoformat()

        id = str(self.id)

        kind = self.kind.value

        name = self.name

        project_id: None | str
        if isinstance(self.project_id, UUID):
            project_id = str(self.project_id)
        else:
            project_id = self.project_id

        tenant_id: None | str
        if isinstance(self.tenant_id, UUID):
            tenant_id = str(self.tenant_id)
        else:
            tenant_id = self.tenant_id

        updated_at = self.updated_at.isoformat()

        archived_at: None | str | Unset
        if isinstance(self.archived_at, Unset):
            archived_at = UNSET
        elif isinstance(self.archived_at, datetime.datetime):
            archived_at = self.archived_at.isoformat()
        else:
            archived_at = self.archived_at

        avatar_url: None | str | Unset
        if isinstance(self.avatar_url, Unset):
            avatar_url = UNSET
        else:
            avatar_url = self.avatar_url

        entity_type: None | str | Unset
        if isinstance(self.entity_type, Unset):
            entity_type = UNSET
        else:
            entity_type = self.entity_type

        entity_type_color: None | str | Unset
        if isinstance(self.entity_type_color, Unset):
            entity_type_color = UNSET
        else:
            entity_type_color = self.entity_type_color

        entity_type_icon: None | str | Unset
        if isinstance(self.entity_type_icon, Unset):
            entity_type_icon = UNSET
        else:
            entity_type_icon = self.entity_type_icon

        last_materialized_at: None | str | Unset
        if isinstance(self.last_materialized_at, Unset):
            last_materialized_at = UNSET
        elif isinstance(self.last_materialized_at, datetime.datetime):
            last_materialized_at = self.last_materialized_at.isoformat()
        else:
            last_materialized_at = self.last_materialized_at

        live: dict[str, Any] | None | Unset
        if isinstance(self.live, Unset):
            live = UNSET
        elif isinstance(self.live, AssetLiveAttachment):
            live = self.live.to_dict()
        else:
            live = self.live

        merged_record_count: int | None | Unset
        if isinstance(self.merged_record_count, Unset):
            merged_record_count = UNSET
        else:
            merged_record_count = self.merged_record_count

        owner_id: None | str | Unset
        if isinstance(self.owner_id, Unset):
            owner_id = UNSET
        elif isinstance(self.owner_id, UUID):
            owner_id = str(self.owner_id)
        else:
            owner_id = self.owner_id

        quality_status = self.quality_status

        screenshot_captured_at: None | str | Unset
        if isinstance(self.screenshot_captured_at, Unset):
            screenshot_captured_at = UNSET
        elif isinstance(self.screenshot_captured_at, datetime.datetime):
            screenshot_captured_at = self.screenshot_captured_at.isoformat()
        else:
            screenshot_captured_at = self.screenshot_captured_at

        screenshot_url: None | str | Unset
        if isinstance(self.screenshot_url, Unset):
            screenshot_url = UNSET
        else:
            screenshot_url = self.screenshot_url

        size_metric: int | None | Unset
        if isinstance(self.size_metric, Unset):
            size_metric = UNSET
        else:
            size_metric = self.size_metric

        source_ref: None | str | Unset
        if isinstance(self.source_ref, Unset):
            source_ref = UNSET
        elif isinstance(self.source_ref, UUID):
            source_ref = str(self.source_ref)
        else:
            source_ref = self.source_ref

        staleness: None | str | Unset
        if isinstance(self.staleness, Unset):
            staleness = UNSET
        else:
            staleness = self.staleness

        staleness_pending_on: dict[str, Any] | None | Unset
        if isinstance(self.staleness_pending_on, Unset):
            staleness_pending_on = UNSET
        elif isinstance(self.staleness_pending_on, AssetRefLabel):
            staleness_pending_on = self.staleness_pending_on.to_dict()
        else:
            staleness_pending_on = self.staleness_pending_on

        tags: list[dict[str, Any]] | Unset = UNSET
        if not isinstance(self.tags, Unset):
            tags = []
            for tags_item_data in self.tags:
                tags_item = tags_item_data.to_dict()
                tags.append(tags_item)

        thumbnail: dict[str, Any] | None | Unset
        if isinstance(self.thumbnail, Unset):
            thumbnail = UNSET
        elif isinstance(self.thumbnail, AssetThumbnailHint):
            thumbnail = self.thumbnail.to_dict()
        else:
            thumbnail = self.thumbnail

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "created_at": created_at,
                "id": id,
                "kind": kind,
                "name": name,
                "project_id": project_id,
                "tenant_id": tenant_id,
                "updated_at": updated_at,
            }
        )
        if archived_at is not UNSET:
            field_dict["archived_at"] = archived_at
        if avatar_url is not UNSET:
            field_dict["avatar_url"] = avatar_url
        if entity_type is not UNSET:
            field_dict["entity_type"] = entity_type
        if entity_type_color is not UNSET:
            field_dict["entity_type_color"] = entity_type_color
        if entity_type_icon is not UNSET:
            field_dict["entity_type_icon"] = entity_type_icon
        if last_materialized_at is not UNSET:
            field_dict["last_materialized_at"] = last_materialized_at
        if live is not UNSET:
            field_dict["live"] = live
        if merged_record_count is not UNSET:
            field_dict["merged_record_count"] = merged_record_count
        if owner_id is not UNSET:
            field_dict["owner_id"] = owner_id
        if quality_status is not UNSET:
            field_dict["quality_status"] = quality_status
        if screenshot_captured_at is not UNSET:
            field_dict["screenshot_captured_at"] = screenshot_captured_at
        if screenshot_url is not UNSET:
            field_dict["screenshot_url"] = screenshot_url
        if size_metric is not UNSET:
            field_dict["size_metric"] = size_metric
        if source_ref is not UNSET:
            field_dict["source_ref"] = source_ref
        if staleness is not UNSET:
            field_dict["staleness"] = staleness
        if staleness_pending_on is not UNSET:
            field_dict["staleness_pending_on"] = staleness_pending_on
        if tags is not UNSET:
            field_dict["tags"] = tags
        if thumbnail is not UNSET:
            field_dict["thumbnail"] = thumbnail

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.asset_live_attachment import AssetLiveAttachment  # noqa: PLC0415
        from ..models.asset_ref_label import AssetRefLabel  # noqa: PLC0415
        from ..models.asset_tag_view import AssetTagView  # noqa: PLC0415
        from ..models.asset_thumbnail_hint import AssetThumbnailHint  # noqa: PLC0415

        d = dict(src_dict)
        created_at = datetime.datetime.fromisoformat(d.pop("created_at"))

        id = UUID(d.pop("id"))

        kind = AssetKind(d.pop("kind"))

        name = d.pop("name")

        def _parse_project_id(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                project_id_type_0 = UUID(data)

                return project_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        project_id = _parse_project_id(d.pop("project_id"))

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

        def _parse_archived_at(data: object) -> datetime.datetime | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                archived_at_type_0 = datetime.datetime.fromisoformat(data)

                return archived_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None | Unset, data)

        archived_at = _parse_archived_at(d.pop("archived_at", UNSET))

        def _parse_avatar_url(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        avatar_url = _parse_avatar_url(d.pop("avatar_url", UNSET))

        def _parse_entity_type(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        entity_type = _parse_entity_type(d.pop("entity_type", UNSET))

        def _parse_entity_type_color(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        entity_type_color = _parse_entity_type_color(d.pop("entity_type_color", UNSET))

        def _parse_entity_type_icon(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        entity_type_icon = _parse_entity_type_icon(d.pop("entity_type_icon", UNSET))

        def _parse_last_materialized_at(data: object) -> datetime.datetime | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                last_materialized_at_type_0 = datetime.datetime.fromisoformat(data)

                return last_materialized_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None | Unset, data)

        last_materialized_at = _parse_last_materialized_at(d.pop("last_materialized_at", UNSET))

        def _parse_live(data: object) -> AssetLiveAttachment | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                live_type_0 = AssetLiveAttachment.from_dict(data)

                return live_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(AssetLiveAttachment | None | Unset, data)

        live = _parse_live(d.pop("live", UNSET))

        def _parse_merged_record_count(data: object) -> int | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(int | None | Unset, data)

        merged_record_count = _parse_merged_record_count(d.pop("merged_record_count", UNSET))

        def _parse_owner_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                owner_id_type_0 = UUID(data)

                return owner_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        owner_id = _parse_owner_id(d.pop("owner_id", UNSET))

        quality_status = d.pop("quality_status", UNSET)

        def _parse_screenshot_captured_at(data: object) -> datetime.datetime | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                screenshot_captured_at_type_0 = datetime.datetime.fromisoformat(data)

                return screenshot_captured_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None | Unset, data)

        screenshot_captured_at = _parse_screenshot_captured_at(d.pop("screenshot_captured_at", UNSET))

        def _parse_screenshot_url(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        screenshot_url = _parse_screenshot_url(d.pop("screenshot_url", UNSET))

        def _parse_size_metric(data: object) -> int | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(int | None | Unset, data)

        size_metric = _parse_size_metric(d.pop("size_metric", UNSET))

        def _parse_source_ref(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                source_ref_type_0 = UUID(data)

                return source_ref_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        source_ref = _parse_source_ref(d.pop("source_ref", UNSET))

        def _parse_staleness(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        staleness = _parse_staleness(d.pop("staleness", UNSET))

        def _parse_staleness_pending_on(data: object) -> AssetRefLabel | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                staleness_pending_on_type_0 = AssetRefLabel.from_dict(data)

                return staleness_pending_on_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(AssetRefLabel | None | Unset, data)

        staleness_pending_on = _parse_staleness_pending_on(d.pop("staleness_pending_on", UNSET))

        _tags = d.pop("tags", UNSET)
        tags: list[AssetTagView] | Unset = UNSET
        if _tags is not UNSET:
            tags = []
            for tags_item_data in _tags:
                tags_item = AssetTagView.from_dict(tags_item_data)

                tags.append(tags_item)

        def _parse_thumbnail(data: object) -> AssetThumbnailHint | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                thumbnail_type_0 = AssetThumbnailHint.from_dict(data)

                return thumbnail_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(AssetThumbnailHint | None | Unset, data)

        thumbnail = _parse_thumbnail(d.pop("thumbnail", UNSET))

        asset_descriptor = cls(
            created_at=created_at,
            id=id,
            kind=kind,
            name=name,
            project_id=project_id,
            tenant_id=tenant_id,
            updated_at=updated_at,
            archived_at=archived_at,
            avatar_url=avatar_url,
            entity_type=entity_type,
            entity_type_color=entity_type_color,
            entity_type_icon=entity_type_icon,
            last_materialized_at=last_materialized_at,
            live=live,
            merged_record_count=merged_record_count,
            owner_id=owner_id,
            quality_status=quality_status,
            screenshot_captured_at=screenshot_captured_at,
            screenshot_url=screenshot_url,
            size_metric=size_metric,
            source_ref=source_ref,
            staleness=staleness,
            staleness_pending_on=staleness_pending_on,
            tags=tags,
            thumbnail=thumbnail,
        )

        asset_descriptor.additional_properties = d
        return asset_descriptor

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
