from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.public_app_publication_read_default_appearance import PublicAppPublicationReadDefaultAppearance
from ..models.public_app_publication_read_theme_mode import PublicAppPublicationReadThemeMode
from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.public_app_evidence_document_read import PublicAppEvidenceDocumentRead
    from ..models.public_app_source_read import PublicAppSourceRead


T = TypeVar("T", bound="PublicAppPublicationRead")


@_attrs_define
class PublicAppPublicationRead:
    """
    Attributes:
        default_appearance (PublicAppPublicationReadDefaultAppearance): What a viewer who has not switched sees first
            when theme_mode is 'system': 'system' follows their device, 'light' or 'dark' opens in that mode. Always
            'system' for a pinned theme.
        id (UUID):
        published_at (datetime.datetime):
        published_by (None | UUID):
        revision (int):
        theme_mode (PublicAppPublicationReadThemeMode): 'system' when each viewer chooses light or dark in Lodge's
            colors; 'light' or 'dark' when the publisher pinned the app to that mode and its colors.
        token (None | str):
        badge_shown (bool | Unset): Whether the app shows the Built with Lodge badge and, on its sign-in screen, the
            line inviting visitors to build their own app with Lodge. Default: True.
        badge_utm_campaign (None | str | Unset): The utm_campaign the badge link carries, or null for the app's id.
        badge_utm_source (None | str | Unset): The utm_source the badge link carries, or null for 'built_with_lodge'.
        evidence_documents (list[PublicAppEvidenceDocumentRead] | Unset):
        favicon (None | str | Unset): The browser tab favicon as a data: URL, or null for Lodge's default.
        logo (None | str | Unset): The brand logo on the sign-in page, as a data: URL, or null for none.
        read_entity_types (list[str] | None | Unset): The entity types the app reads. When anyone with the link may open
            the app, its visitors are answered for these types only. Null when the app reads in a way that cannot be limited
            to types, so its link gives out every record in the project, and for callers who may not manage the publication.
        sources (list[PublicAppSourceRead] | Unset):
        subdomain_base (None | str | Unset): Base domain for self-serve app subdomains (e.g. 'lodge.ac'), or null if
            disabled.
        subdomain_slug (None | str | Unset): Self-serve subdomain label under subdomain_base, or null if unset.
        subdomain_url (None | str | Unset): Full https://<slug>.<base> address when a subdomain is configured.
        viewer_source_project_ids (list[UUID] | Unset):
    """

    default_appearance: PublicAppPublicationReadDefaultAppearance
    id: UUID
    published_at: datetime.datetime
    published_by: None | UUID
    revision: int
    theme_mode: PublicAppPublicationReadThemeMode
    token: None | str
    badge_shown: bool | Unset = True
    badge_utm_campaign: None | str | Unset = UNSET
    badge_utm_source: None | str | Unset = UNSET
    evidence_documents: list[PublicAppEvidenceDocumentRead] | Unset = UNSET
    favicon: None | str | Unset = UNSET
    logo: None | str | Unset = UNSET
    read_entity_types: list[str] | None | Unset = UNSET
    sources: list[PublicAppSourceRead] | Unset = UNSET
    subdomain_base: None | str | Unset = UNSET
    subdomain_slug: None | str | Unset = UNSET
    subdomain_url: None | str | Unset = UNSET
    viewer_source_project_ids: list[UUID] | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        default_appearance = self.default_appearance.value

        id = str(self.id)

        published_at = self.published_at.isoformat()

        published_by: None | str
        if isinstance(self.published_by, UUID):
            published_by = str(self.published_by)
        else:
            published_by = self.published_by

        revision = self.revision

        theme_mode = self.theme_mode.value

        token: None | str
        token = self.token

        badge_shown = self.badge_shown

        badge_utm_campaign: None | str | Unset
        if isinstance(self.badge_utm_campaign, Unset):
            badge_utm_campaign = UNSET
        else:
            badge_utm_campaign = self.badge_utm_campaign

        badge_utm_source: None | str | Unset
        if isinstance(self.badge_utm_source, Unset):
            badge_utm_source = UNSET
        else:
            badge_utm_source = self.badge_utm_source

        evidence_documents: list[dict[str, Any]] | Unset = UNSET
        if not isinstance(self.evidence_documents, Unset):
            evidence_documents = []
            for evidence_documents_item_data in self.evidence_documents:
                evidence_documents_item = evidence_documents_item_data.to_dict()
                evidence_documents.append(evidence_documents_item)

        favicon: None | str | Unset
        if isinstance(self.favicon, Unset):
            favicon = UNSET
        else:
            favicon = self.favicon

        logo: None | str | Unset
        if isinstance(self.logo, Unset):
            logo = UNSET
        else:
            logo = self.logo

        read_entity_types: list[str] | None | Unset
        if isinstance(self.read_entity_types, Unset):
            read_entity_types = UNSET
        elif isinstance(self.read_entity_types, list):
            read_entity_types = self.read_entity_types

        else:
            read_entity_types = self.read_entity_types

        sources: list[dict[str, Any]] | Unset = UNSET
        if not isinstance(self.sources, Unset):
            sources = []
            for sources_item_data in self.sources:
                sources_item = sources_item_data.to_dict()
                sources.append(sources_item)

        subdomain_base: None | str | Unset
        if isinstance(self.subdomain_base, Unset):
            subdomain_base = UNSET
        else:
            subdomain_base = self.subdomain_base

        subdomain_slug: None | str | Unset
        if isinstance(self.subdomain_slug, Unset):
            subdomain_slug = UNSET
        else:
            subdomain_slug = self.subdomain_slug

        subdomain_url: None | str | Unset
        if isinstance(self.subdomain_url, Unset):
            subdomain_url = UNSET
        else:
            subdomain_url = self.subdomain_url

        viewer_source_project_ids: list[str] | Unset = UNSET
        if not isinstance(self.viewer_source_project_ids, Unset):
            viewer_source_project_ids = []
            for viewer_source_project_ids_item_data in self.viewer_source_project_ids:
                viewer_source_project_ids_item = str(viewer_source_project_ids_item_data)
                viewer_source_project_ids.append(viewer_source_project_ids_item)

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "default_appearance": default_appearance,
                "id": id,
                "published_at": published_at,
                "published_by": published_by,
                "revision": revision,
                "theme_mode": theme_mode,
                "token": token,
            }
        )
        if badge_shown is not UNSET:
            field_dict["badge_shown"] = badge_shown
        if badge_utm_campaign is not UNSET:
            field_dict["badge_utm_campaign"] = badge_utm_campaign
        if badge_utm_source is not UNSET:
            field_dict["badge_utm_source"] = badge_utm_source
        if evidence_documents is not UNSET:
            field_dict["evidence_documents"] = evidence_documents
        if favicon is not UNSET:
            field_dict["favicon"] = favicon
        if logo is not UNSET:
            field_dict["logo"] = logo
        if read_entity_types is not UNSET:
            field_dict["read_entity_types"] = read_entity_types
        if sources is not UNSET:
            field_dict["sources"] = sources
        if subdomain_base is not UNSET:
            field_dict["subdomain_base"] = subdomain_base
        if subdomain_slug is not UNSET:
            field_dict["subdomain_slug"] = subdomain_slug
        if subdomain_url is not UNSET:
            field_dict["subdomain_url"] = subdomain_url
        if viewer_source_project_ids is not UNSET:
            field_dict["viewer_source_project_ids"] = viewer_source_project_ids

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.public_app_evidence_document_read import PublicAppEvidenceDocumentRead  # noqa: PLC0415
        from ..models.public_app_source_read import PublicAppSourceRead  # noqa: PLC0415

        d = dict(src_dict)
        default_appearance = PublicAppPublicationReadDefaultAppearance(d.pop("default_appearance"))

        id = UUID(d.pop("id"))

        published_at = datetime.datetime.fromisoformat(d.pop("published_at"))

        def _parse_published_by(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                published_by_type_0 = UUID(data)

                return published_by_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        published_by = _parse_published_by(d.pop("published_by"))

        revision = d.pop("revision")

        theme_mode = PublicAppPublicationReadThemeMode(d.pop("theme_mode"))

        def _parse_token(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        token = _parse_token(d.pop("token"))

        badge_shown = d.pop("badge_shown", UNSET)

        def _parse_badge_utm_campaign(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        badge_utm_campaign = _parse_badge_utm_campaign(d.pop("badge_utm_campaign", UNSET))

        def _parse_badge_utm_source(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        badge_utm_source = _parse_badge_utm_source(d.pop("badge_utm_source", UNSET))

        _evidence_documents = d.pop("evidence_documents", UNSET)
        evidence_documents: list[PublicAppEvidenceDocumentRead] | Unset = UNSET
        if _evidence_documents is not UNSET:
            evidence_documents = []
            for evidence_documents_item_data in _evidence_documents:
                evidence_documents_item = PublicAppEvidenceDocumentRead.from_dict(evidence_documents_item_data)

                evidence_documents.append(evidence_documents_item)

        def _parse_favicon(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        favicon = _parse_favicon(d.pop("favicon", UNSET))

        def _parse_logo(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        logo = _parse_logo(d.pop("logo", UNSET))

        def _parse_read_entity_types(data: object) -> list[str] | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, list):
                    raise TypeError()
                read_entity_types_type_0 = cast(list[str], data)

                return read_entity_types_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[str] | None | Unset, data)

        read_entity_types = _parse_read_entity_types(d.pop("read_entity_types", UNSET))

        _sources = d.pop("sources", UNSET)
        sources: list[PublicAppSourceRead] | Unset = UNSET
        if _sources is not UNSET:
            sources = []
            for sources_item_data in _sources:
                sources_item = PublicAppSourceRead.from_dict(sources_item_data)

                sources.append(sources_item)

        def _parse_subdomain_base(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        subdomain_base = _parse_subdomain_base(d.pop("subdomain_base", UNSET))

        def _parse_subdomain_slug(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        subdomain_slug = _parse_subdomain_slug(d.pop("subdomain_slug", UNSET))

        def _parse_subdomain_url(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        subdomain_url = _parse_subdomain_url(d.pop("subdomain_url", UNSET))

        _viewer_source_project_ids = d.pop("viewer_source_project_ids", UNSET)
        viewer_source_project_ids: list[UUID] | Unset = UNSET
        if _viewer_source_project_ids is not UNSET:
            viewer_source_project_ids = []
            for viewer_source_project_ids_item_data in _viewer_source_project_ids:
                viewer_source_project_ids_item = UUID(viewer_source_project_ids_item_data)

                viewer_source_project_ids.append(viewer_source_project_ids_item)

        public_app_publication_read = cls(
            default_appearance=default_appearance,
            id=id,
            published_at=published_at,
            published_by=published_by,
            revision=revision,
            theme_mode=theme_mode,
            token=token,
            badge_shown=badge_shown,
            badge_utm_campaign=badge_utm_campaign,
            badge_utm_source=badge_utm_source,
            evidence_documents=evidence_documents,
            favicon=favicon,
            logo=logo,
            read_entity_types=read_entity_types,
            sources=sources,
            subdomain_base=subdomain_base,
            subdomain_slug=subdomain_slug,
            subdomain_url=subdomain_url,
            viewer_source_project_ids=viewer_source_project_ids,
        )

        public_app_publication_read.additional_properties = d
        return public_app_publication_read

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
