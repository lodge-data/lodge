from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.public_app_publication_read import PublicAppPublicationRead
    from ..models.writeback_review import WritebackReview


T = TypeVar("T", bound="AppBuildPublicationRead")


@_attrs_define
class AppBuildPublicationRead:
    """
    Attributes:
        can_manage (bool):
        publication (None | PublicAppPublicationRead):
        url (None | str):
        can_manage_custom_domains (bool | Unset): Whether the caller may open organization Custom Domains settings.
            Default: False.
        subdomain_base (None | str | Unset): Base domain for self-serve app subdomains (e.g. 'lodge.ac'), or null if
            disabled.
        writeback_review (None | Unset | WritebackReview):
        writeback_warnings (list[str] | Unset):
    """

    can_manage: bool
    publication: None | PublicAppPublicationRead
    url: None | str
    can_manage_custom_domains: bool | Unset = False
    subdomain_base: None | str | Unset = UNSET
    writeback_review: None | Unset | WritebackReview = UNSET
    writeback_warnings: list[str] | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.public_app_publication_read import PublicAppPublicationRead  # noqa: PLC0415
        from ..models.writeback_review import WritebackReview  # noqa: PLC0415

        can_manage = self.can_manage

        publication: dict[str, Any] | None
        if isinstance(self.publication, PublicAppPublicationRead):
            publication = self.publication.to_dict()
        else:
            publication = self.publication

        url: None | str
        url = self.url

        can_manage_custom_domains = self.can_manage_custom_domains

        subdomain_base: None | str | Unset
        if isinstance(self.subdomain_base, Unset):
            subdomain_base = UNSET
        else:
            subdomain_base = self.subdomain_base

        writeback_review: dict[str, Any] | None | Unset
        if isinstance(self.writeback_review, Unset):
            writeback_review = UNSET
        elif isinstance(self.writeback_review, WritebackReview):
            writeback_review = self.writeback_review.to_dict()
        else:
            writeback_review = self.writeback_review

        writeback_warnings: list[str] | Unset = UNSET
        if not isinstance(self.writeback_warnings, Unset):
            writeback_warnings = self.writeback_warnings

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "can_manage": can_manage,
                "publication": publication,
                "url": url,
            }
        )
        if can_manage_custom_domains is not UNSET:
            field_dict["can_manage_custom_domains"] = can_manage_custom_domains
        if subdomain_base is not UNSET:
            field_dict["subdomain_base"] = subdomain_base
        if writeback_review is not UNSET:
            field_dict["writeback_review"] = writeback_review
        if writeback_warnings is not UNSET:
            field_dict["writeback_warnings"] = writeback_warnings

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.public_app_publication_read import PublicAppPublicationRead  # noqa: PLC0415
        from ..models.writeback_review import WritebackReview  # noqa: PLC0415

        d = dict(src_dict)
        can_manage = d.pop("can_manage")

        def _parse_publication(data: object) -> None | PublicAppPublicationRead:
            if data is None:
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                publication_type_0 = PublicAppPublicationRead.from_dict(data)

                return publication_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | PublicAppPublicationRead, data)

        publication = _parse_publication(d.pop("publication"))

        def _parse_url(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        url = _parse_url(d.pop("url"))

        can_manage_custom_domains = d.pop("can_manage_custom_domains", UNSET)

        def _parse_subdomain_base(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        subdomain_base = _parse_subdomain_base(d.pop("subdomain_base", UNSET))

        def _parse_writeback_review(data: object) -> None | Unset | WritebackReview:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                writeback_review_type_0 = WritebackReview.from_dict(data)

                return writeback_review_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | WritebackReview, data)

        writeback_review = _parse_writeback_review(d.pop("writeback_review", UNSET))

        writeback_warnings = cast(list[str], d.pop("writeback_warnings", UNSET))

        app_build_publication_read = cls(
            can_manage=can_manage,
            publication=publication,
            url=url,
            can_manage_custom_domains=can_manage_custom_domains,
            subdomain_base=subdomain_base,
            writeback_review=writeback_review,
            writeback_warnings=writeback_warnings,
        )

        app_build_publication_read.additional_properties = d
        return app_build_publication_read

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
