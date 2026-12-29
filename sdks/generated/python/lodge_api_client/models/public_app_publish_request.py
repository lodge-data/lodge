from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.public_app_publish_request_theme import PublicAppPublishRequestTheme


T = TypeVar("T", bound="PublicAppPublishRequest")


@_attrs_define
class PublicAppPublishRequest:
    """A compiled app revision, as the workspace compiler produced it.

    Attributes:
        javascript (str):
        revision (int):
        theme (PublicAppPublishRequestTheme): How the published app is themed: {mode, tone, tokens, default_appearance,
            logo, favicon}. mode 'system' (the default for new publications) uses Lodge's own palette and lets each viewer
            switch between light and dark; it carries no tokens. Its default_appearance decides what a viewer who has not
            switched sees, on the app and its sign-in page: 'system' (the default) follows their device, 'light' or 'dark'
            opens in that mode. A viewer's own switch always wins. mode 'light' or 'dark' pins the app to that mode with no
            switch, and tokens (CSS custom properties such as --primary) then override Lodge's palette, for example with the
            tenant's brand colors; a pinned theme's default_appearance must be 'system'. tone is 'neutral' or 'warm'. logo
            is the app's brand logo, shown above its name on the sign-in page; favicon is the browser tab icon shown on both
            the sign-in page and the loaded app. Each accepts SVG markup or a base64 data: URL of a PNG, JPEG, WebP or SVG
            image, at most 64 KB. SVG is cleaned of scripts, styles and external references and may not draw more than a
            bounded number of shapes, images are re-encoded without their metadata, and outside URLs are refused. The logo
            is shown only on the sign-in page, not in the app's manifest; favicon is carried in both. The theme is complete
            on each publish: omit logo or favicon to publish without it.
        css (str | Unset):  Default: ''.
        evidence_document_ids (list[UUID] | None | Unset): The documents the app releases to its viewers as evidence, as
            the complete list. Omitted, they are left as they are. Each must be a document the publisher reads in a project
            the app reads.
        source_project_ids (list[UUID] | None | Unset): The other projects the app reads, as the complete list. Omitted,
            they are left as they are. Each must be a project the publisher reads and stays pending until its owners approve
            it.
        subdomain_slug (None | str | Unset): Optional self-serve subdomain label under the deployment's app subdomain
            base (for example 'basketball' for basketball.lodge.ac) to claim atomically on publish.
    """

    javascript: str
    revision: int
    theme: PublicAppPublishRequestTheme
    css: str | Unset = ""
    evidence_document_ids: list[UUID] | None | Unset = UNSET
    source_project_ids: list[UUID] | None | Unset = UNSET
    subdomain_slug: None | str | Unset = UNSET

    def to_dict(self) -> dict[str, Any]:
        javascript = self.javascript

        revision = self.revision

        theme = self.theme.to_dict()

        css = self.css

        evidence_document_ids: list[str] | None | Unset
        if isinstance(self.evidence_document_ids, Unset):
            evidence_document_ids = UNSET
        elif isinstance(self.evidence_document_ids, list):
            evidence_document_ids = []
            for evidence_document_ids_type_0_item_data in self.evidence_document_ids:
                evidence_document_ids_type_0_item = str(evidence_document_ids_type_0_item_data)
                evidence_document_ids.append(evidence_document_ids_type_0_item)

        else:
            evidence_document_ids = self.evidence_document_ids

        source_project_ids: list[str] | None | Unset
        if isinstance(self.source_project_ids, Unset):
            source_project_ids = UNSET
        elif isinstance(self.source_project_ids, list):
            source_project_ids = []
            for source_project_ids_type_0_item_data in self.source_project_ids:
                source_project_ids_type_0_item = str(source_project_ids_type_0_item_data)
                source_project_ids.append(source_project_ids_type_0_item)

        else:
            source_project_ids = self.source_project_ids

        subdomain_slug: None | str | Unset
        if isinstance(self.subdomain_slug, Unset):
            subdomain_slug = UNSET
        else:
            subdomain_slug = self.subdomain_slug

        field_dict: dict[str, Any] = {}

        field_dict.update(
            {
                "javascript": javascript,
                "revision": revision,
                "theme": theme,
            }
        )
        if css is not UNSET:
            field_dict["css"] = css
        if evidence_document_ids is not UNSET:
            field_dict["evidence_document_ids"] = evidence_document_ids
        if source_project_ids is not UNSET:
            field_dict["source_project_ids"] = source_project_ids
        if subdomain_slug is not UNSET:
            field_dict["subdomain_slug"] = subdomain_slug

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.public_app_publish_request_theme import PublicAppPublishRequestTheme  # noqa: PLC0415

        d = dict(src_dict)
        javascript = d.pop("javascript")

        revision = d.pop("revision")

        theme = PublicAppPublishRequestTheme.from_dict(d.pop("theme"))

        css = d.pop("css", UNSET)

        def _parse_evidence_document_ids(data: object) -> list[UUID] | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, list):
                    raise TypeError()
                evidence_document_ids_type_0 = []
                _evidence_document_ids_type_0 = data
                for evidence_document_ids_type_0_item_data in _evidence_document_ids_type_0:
                    evidence_document_ids_type_0_item = UUID(evidence_document_ids_type_0_item_data)

                    evidence_document_ids_type_0.append(evidence_document_ids_type_0_item)

                return evidence_document_ids_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[UUID] | None | Unset, data)

        evidence_document_ids = _parse_evidence_document_ids(d.pop("evidence_document_ids", UNSET))

        def _parse_source_project_ids(data: object) -> list[UUID] | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, list):
                    raise TypeError()
                source_project_ids_type_0 = []
                _source_project_ids_type_0 = data
                for source_project_ids_type_0_item_data in _source_project_ids_type_0:
                    source_project_ids_type_0_item = UUID(source_project_ids_type_0_item_data)

                    source_project_ids_type_0.append(source_project_ids_type_0_item)

                return source_project_ids_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[UUID] | None | Unset, data)

        source_project_ids = _parse_source_project_ids(d.pop("source_project_ids", UNSET))

        def _parse_subdomain_slug(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        subdomain_slug = _parse_subdomain_slug(d.pop("subdomain_slug", UNSET))

        public_app_publish_request = cls(
            javascript=javascript,
            revision=revision,
            theme=theme,
            css=css,
            evidence_document_ids=evidence_document_ids,
            source_project_ids=source_project_ids,
            subdomain_slug=subdomain_slug,
        )

        return public_app_publish_request
