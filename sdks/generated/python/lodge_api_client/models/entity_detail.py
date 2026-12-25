from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.entity_detail_properties import EntityDetailProperties
    from ..models.entity_detail_property_provenance import EntityDetailPropertyProvenance
    from ..models.entity_facet_map import EntityFacetMap
    from ..models.entity_profile import EntityProfile
    from ..models.entity_proposal_counts import EntityProposalCounts
    from ..models.entity_relationship_row import EntityRelationshipRow
    from ..models.entity_source import EntitySource
    from ..models.relationship_window import RelationshipWindow
    from ..models.resolved_record import ResolvedRecord


T = TypeVar("T", bound="EntityDetail")


@_attrs_define
class EntityDetail:
    """``GET /ontology/entities/{entity_id}``.

    Attributes:
        aliases (list[str]):
        canonical_name (None | str): Canonical entity name.
        context_summary (str):
        entity_type (str):
        facet_map (EntityFacetMap): Specializations reachable from the entity, grouped for navigation.
        id (UUID):
        mention_count (int):
        merged_record_count (int):
        profile (EntityProfile | None):
        properties (EntityDetailProperties): Caller-defined values. Properties the viewer cannot read are absent.
        property_provenance (EntityDetailPropertyProvenance):
        proposal_counts (EntityProposalCounts):
        redirect (bool): true when `requested_id` was merged away and this is its surviving entity.
        relationships (list[EntityRelationshipRow]):
        relationships_window (RelationshipWindow): Mirrors ``RelationshipReadModelWindow.meta()``.
        requested_id (UUID): The id the request named. Differs from `id` when it was merged away.
        resolution_state (str): "resolved", "pending", or "ungoverned".
        source_documents (list[None | str]): sources[].document_id, in order.
        sources (list[EntitySource]):
        entity_type_color (None | str | Unset): #rrggbb color chosen for the entity type, or null.
        entity_type_icon (None | str | Unset): Icon chosen for the entity type, or null.
        merged_member_names (list[str] | None | Unset): Other names merged into this entity.
        project_id (None | Unset | UUID): The project that owns the entity, which can differ from the request's
            `project_id` for a record of another project. null for a published-app viewer.
        property_provenance_summary_status (None | str | Unset): "unavailable_profile_refresh" when property_provenance
            could not be built.
        resolved_records (list[ResolvedRecord] | None | Unset):
    """

    aliases: list[str]
    canonical_name: None | str
    context_summary: str
    entity_type: str
    facet_map: EntityFacetMap
    id: UUID
    mention_count: int
    merged_record_count: int
    profile: EntityProfile | None
    properties: EntityDetailProperties
    property_provenance: EntityDetailPropertyProvenance
    proposal_counts: EntityProposalCounts
    redirect: bool
    relationships: list[EntityRelationshipRow]
    relationships_window: RelationshipWindow
    requested_id: UUID
    resolution_state: str
    source_documents: list[None | str]
    sources: list[EntitySource]
    entity_type_color: None | str | Unset = UNSET
    entity_type_icon: None | str | Unset = UNSET
    merged_member_names: list[str] | None | Unset = UNSET
    project_id: None | Unset | UUID = UNSET
    property_provenance_summary_status: None | str | Unset = UNSET
    resolved_records: list[ResolvedRecord] | None | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.entity_profile import EntityProfile  # noqa: PLC0415

        aliases = self.aliases

        canonical_name: None | str
        canonical_name = self.canonical_name

        context_summary = self.context_summary

        entity_type = self.entity_type

        facet_map = self.facet_map.to_dict()

        id = str(self.id)

        mention_count = self.mention_count

        merged_record_count = self.merged_record_count

        profile: dict[str, Any] | None
        if isinstance(self.profile, EntityProfile):
            profile = self.profile.to_dict()
        else:
            profile = self.profile

        properties = self.properties.to_dict()

        property_provenance = self.property_provenance.to_dict()

        proposal_counts = self.proposal_counts.to_dict()

        redirect = self.redirect

        relationships = []
        for relationships_item_data in self.relationships:
            relationships_item = relationships_item_data.to_dict()
            relationships.append(relationships_item)

        relationships_window = self.relationships_window.to_dict()

        requested_id = str(self.requested_id)

        resolution_state = self.resolution_state

        source_documents = []
        for source_documents_item_data in self.source_documents:
            source_documents_item: None | str
            source_documents_item = source_documents_item_data
            source_documents.append(source_documents_item)

        sources = []
        for sources_item_data in self.sources:
            sources_item = sources_item_data.to_dict()
            sources.append(sources_item)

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

        merged_member_names: list[str] | None | Unset
        if isinstance(self.merged_member_names, Unset):
            merged_member_names = UNSET
        elif isinstance(self.merged_member_names, list):
            merged_member_names = self.merged_member_names

        else:
            merged_member_names = self.merged_member_names

        project_id: None | str | Unset
        if isinstance(self.project_id, Unset):
            project_id = UNSET
        elif isinstance(self.project_id, UUID):
            project_id = str(self.project_id)
        else:
            project_id = self.project_id

        property_provenance_summary_status: None | str | Unset
        if isinstance(self.property_provenance_summary_status, Unset):
            property_provenance_summary_status = UNSET
        else:
            property_provenance_summary_status = self.property_provenance_summary_status

        resolved_records: list[dict[str, Any]] | None | Unset
        if isinstance(self.resolved_records, Unset):
            resolved_records = UNSET
        elif isinstance(self.resolved_records, list):
            resolved_records = []
            for resolved_records_type_0_item_data in self.resolved_records:
                resolved_records_type_0_item = resolved_records_type_0_item_data.to_dict()
                resolved_records.append(resolved_records_type_0_item)

        else:
            resolved_records = self.resolved_records

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "aliases": aliases,
                "canonical_name": canonical_name,
                "context_summary": context_summary,
                "entity_type": entity_type,
                "facet_map": facet_map,
                "id": id,
                "mention_count": mention_count,
                "merged_record_count": merged_record_count,
                "profile": profile,
                "properties": properties,
                "property_provenance": property_provenance,
                "proposal_counts": proposal_counts,
                "redirect": redirect,
                "relationships": relationships,
                "relationships_window": relationships_window,
                "requested_id": requested_id,
                "resolution_state": resolution_state,
                "source_documents": source_documents,
                "sources": sources,
            }
        )
        if entity_type_color is not UNSET:
            field_dict["entity_type_color"] = entity_type_color
        if entity_type_icon is not UNSET:
            field_dict["entity_type_icon"] = entity_type_icon
        if merged_member_names is not UNSET:
            field_dict["merged_member_names"] = merged_member_names
        if project_id is not UNSET:
            field_dict["project_id"] = project_id
        if property_provenance_summary_status is not UNSET:
            field_dict["property_provenance_summary_status"] = property_provenance_summary_status
        if resolved_records is not UNSET:
            field_dict["resolved_records"] = resolved_records

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.entity_detail_properties import EntityDetailProperties  # noqa: PLC0415
        from ..models.entity_detail_property_provenance import EntityDetailPropertyProvenance  # noqa: PLC0415
        from ..models.entity_facet_map import EntityFacetMap  # noqa: PLC0415
        from ..models.entity_profile import EntityProfile  # noqa: PLC0415
        from ..models.entity_proposal_counts import EntityProposalCounts  # noqa: PLC0415
        from ..models.entity_relationship_row import EntityRelationshipRow  # noqa: PLC0415
        from ..models.entity_source import EntitySource  # noqa: PLC0415
        from ..models.relationship_window import RelationshipWindow  # noqa: PLC0415
        from ..models.resolved_record import ResolvedRecord  # noqa: PLC0415

        d = dict(src_dict)
        aliases = cast(list[str], d.pop("aliases"))

        def _parse_canonical_name(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        canonical_name = _parse_canonical_name(d.pop("canonical_name"))

        context_summary = d.pop("context_summary")

        entity_type = d.pop("entity_type")

        facet_map = EntityFacetMap.from_dict(d.pop("facet_map"))

        id = UUID(d.pop("id"))

        mention_count = d.pop("mention_count")

        merged_record_count = d.pop("merged_record_count")

        def _parse_profile(data: object) -> EntityProfile | None:
            if data is None:
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                profile_type_0 = EntityProfile.from_dict(data)

                return profile_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(EntityProfile | None, data)

        profile = _parse_profile(d.pop("profile"))

        properties = EntityDetailProperties.from_dict(d.pop("properties"))

        property_provenance = EntityDetailPropertyProvenance.from_dict(d.pop("property_provenance"))

        proposal_counts = EntityProposalCounts.from_dict(d.pop("proposal_counts"))

        redirect = d.pop("redirect")

        relationships = []
        _relationships = d.pop("relationships")
        for relationships_item_data in _relationships:
            relationships_item = EntityRelationshipRow.from_dict(relationships_item_data)

            relationships.append(relationships_item)

        relationships_window = RelationshipWindow.from_dict(d.pop("relationships_window"))

        requested_id = UUID(d.pop("requested_id"))

        resolution_state = d.pop("resolution_state")

        source_documents = []
        _source_documents = d.pop("source_documents")
        for source_documents_item_data in _source_documents:

            def _parse_source_documents_item(data: object) -> None | str:
                if data is None:
                    return data
                return cast(None | str, data)

            source_documents_item = _parse_source_documents_item(source_documents_item_data)

            source_documents.append(source_documents_item)

        sources = []
        _sources = d.pop("sources")
        for sources_item_data in _sources:
            sources_item = EntitySource.from_dict(sources_item_data)

            sources.append(sources_item)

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

        def _parse_merged_member_names(data: object) -> list[str] | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, list):
                    raise TypeError()
                merged_member_names_type_0 = cast(list[str], data)

                return merged_member_names_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[str] | None | Unset, data)

        merged_member_names = _parse_merged_member_names(d.pop("merged_member_names", UNSET))

        def _parse_project_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                project_id_type_0 = UUID(data)

                return project_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        project_id = _parse_project_id(d.pop("project_id", UNSET))

        def _parse_property_provenance_summary_status(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        property_provenance_summary_status = _parse_property_provenance_summary_status(
            d.pop("property_provenance_summary_status", UNSET)
        )

        def _parse_resolved_records(data: object) -> list[ResolvedRecord] | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, list):
                    raise TypeError()
                resolved_records_type_0 = []
                _resolved_records_type_0 = data
                for resolved_records_type_0_item_data in _resolved_records_type_0:
                    resolved_records_type_0_item = ResolvedRecord.from_dict(resolved_records_type_0_item_data)

                    resolved_records_type_0.append(resolved_records_type_0_item)

                return resolved_records_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[ResolvedRecord] | None | Unset, data)

        resolved_records = _parse_resolved_records(d.pop("resolved_records", UNSET))

        entity_detail = cls(
            aliases=aliases,
            canonical_name=canonical_name,
            context_summary=context_summary,
            entity_type=entity_type,
            facet_map=facet_map,
            id=id,
            mention_count=mention_count,
            merged_record_count=merged_record_count,
            profile=profile,
            properties=properties,
            property_provenance=property_provenance,
            proposal_counts=proposal_counts,
            redirect=redirect,
            relationships=relationships,
            relationships_window=relationships_window,
            requested_id=requested_id,
            resolution_state=resolution_state,
            source_documents=source_documents,
            sources=sources,
            entity_type_color=entity_type_color,
            entity_type_icon=entity_type_icon,
            merged_member_names=merged_member_names,
            project_id=project_id,
            property_provenance_summary_status=property_provenance_summary_status,
            resolved_records=resolved_records,
        )

        entity_detail.additional_properties = d
        return entity_detail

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
