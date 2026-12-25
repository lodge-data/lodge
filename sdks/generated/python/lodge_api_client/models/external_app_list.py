from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.external_app_read import ExternalAppRead
    from ..models.writeback_review import WritebackReview


T = TypeVar("T", bound="ExternalAppList")


@_attrs_define
class ExternalAppList:
    """
    Attributes:
        apps (list[ExternalAppRead]):
        can_manage (bool):
        writeback_review (None | Unset | WritebackReview):
        writeback_warnings (list[str] | Unset):
    """

    apps: list[ExternalAppRead]
    can_manage: bool
    writeback_review: None | Unset | WritebackReview = UNSET
    writeback_warnings: list[str] | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.writeback_review import WritebackReview  # noqa: PLC0415

        apps = []
        for apps_item_data in self.apps:
            apps_item = apps_item_data.to_dict()
            apps.append(apps_item)

        can_manage = self.can_manage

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
                "apps": apps,
                "can_manage": can_manage,
            }
        )
        if writeback_review is not UNSET:
            field_dict["writeback_review"] = writeback_review
        if writeback_warnings is not UNSET:
            field_dict["writeback_warnings"] = writeback_warnings

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.external_app_read import ExternalAppRead  # noqa: PLC0415
        from ..models.writeback_review import WritebackReview  # noqa: PLC0415

        d = dict(src_dict)
        apps = []
        _apps = d.pop("apps")
        for apps_item_data in _apps:
            apps_item = ExternalAppRead.from_dict(apps_item_data)

            apps.append(apps_item)

        can_manage = d.pop("can_manage")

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

        external_app_list = cls(
            apps=apps,
            can_manage=can_manage,
            writeback_review=writeback_review,
            writeback_warnings=writeback_warnings,
        )

        external_app_list.additional_properties = d
        return external_app_list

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
