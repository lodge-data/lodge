from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.relationship_freshness import RelationshipFreshness
    from ..models.relationship_projection_output_locator_type_0 import RelationshipProjectionOutputLocatorType0
    from ..models.relationship_projection_source_locator_type_0 import RelationshipProjectionSourceLocatorType0


T = TypeVar("T", bound="RelationshipProjection")


@_attrs_define
class RelationshipProjection:
    """Where the relationship was projected from, flattened for the detail read.

    Attributes:
        confidence (float | None | Unset):
        freshness (None | RelationshipFreshness | Unset):
        output_locator (None | RelationshipProjectionOutputLocatorType0 | Unset):
        projection_run_id (None | Unset | UUID):
        projector_id (None | str | Unset):
        review_status (None | str | Unset):
        source_asset_id (None | Unset | UUID):
        source_asset_kind (None | str | Unset):
        source_locator (None | RelationshipProjectionSourceLocatorType0 | Unset):
        write_scope (None | str | Unset):
    """

    confidence: float | None | Unset = UNSET
    freshness: None | RelationshipFreshness | Unset = UNSET
    output_locator: None | RelationshipProjectionOutputLocatorType0 | Unset = UNSET
    projection_run_id: None | Unset | UUID = UNSET
    projector_id: None | str | Unset = UNSET
    review_status: None | str | Unset = UNSET
    source_asset_id: None | Unset | UUID = UNSET
    source_asset_kind: None | str | Unset = UNSET
    source_locator: None | RelationshipProjectionSourceLocatorType0 | Unset = UNSET
    write_scope: None | str | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.relationship_freshness import RelationshipFreshness  # noqa: PLC0415
        from ..models.relationship_projection_output_locator_type_0 import RelationshipProjectionOutputLocatorType0  # noqa: PLC0415
        from ..models.relationship_projection_source_locator_type_0 import RelationshipProjectionSourceLocatorType0  # noqa: PLC0415

        confidence: float | None | Unset
        if isinstance(self.confidence, Unset):
            confidence = UNSET
        else:
            confidence = self.confidence

        freshness: dict[str, Any] | None | Unset
        if isinstance(self.freshness, Unset):
            freshness = UNSET
        elif isinstance(self.freshness, RelationshipFreshness):
            freshness = self.freshness.to_dict()
        else:
            freshness = self.freshness

        output_locator: dict[str, Any] | None | Unset
        if isinstance(self.output_locator, Unset):
            output_locator = UNSET
        elif isinstance(self.output_locator, RelationshipProjectionOutputLocatorType0):
            output_locator = self.output_locator.to_dict()
        else:
            output_locator = self.output_locator

        projection_run_id: None | str | Unset
        if isinstance(self.projection_run_id, Unset):
            projection_run_id = UNSET
        elif isinstance(self.projection_run_id, UUID):
            projection_run_id = str(self.projection_run_id)
        else:
            projection_run_id = self.projection_run_id

        projector_id: None | str | Unset
        if isinstance(self.projector_id, Unset):
            projector_id = UNSET
        else:
            projector_id = self.projector_id

        review_status: None | str | Unset
        if isinstance(self.review_status, Unset):
            review_status = UNSET
        else:
            review_status = self.review_status

        source_asset_id: None | str | Unset
        if isinstance(self.source_asset_id, Unset):
            source_asset_id = UNSET
        elif isinstance(self.source_asset_id, UUID):
            source_asset_id = str(self.source_asset_id)
        else:
            source_asset_id = self.source_asset_id

        source_asset_kind: None | str | Unset
        if isinstance(self.source_asset_kind, Unset):
            source_asset_kind = UNSET
        else:
            source_asset_kind = self.source_asset_kind

        source_locator: dict[str, Any] | None | Unset
        if isinstance(self.source_locator, Unset):
            source_locator = UNSET
        elif isinstance(self.source_locator, RelationshipProjectionSourceLocatorType0):
            source_locator = self.source_locator.to_dict()
        else:
            source_locator = self.source_locator

        write_scope: None | str | Unset
        if isinstance(self.write_scope, Unset):
            write_scope = UNSET
        else:
            write_scope = self.write_scope

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update({})
        if confidence is not UNSET:
            field_dict["confidence"] = confidence
        if freshness is not UNSET:
            field_dict["freshness"] = freshness
        if output_locator is not UNSET:
            field_dict["output_locator"] = output_locator
        if projection_run_id is not UNSET:
            field_dict["projection_run_id"] = projection_run_id
        if projector_id is not UNSET:
            field_dict["projector_id"] = projector_id
        if review_status is not UNSET:
            field_dict["review_status"] = review_status
        if source_asset_id is not UNSET:
            field_dict["source_asset_id"] = source_asset_id
        if source_asset_kind is not UNSET:
            field_dict["source_asset_kind"] = source_asset_kind
        if source_locator is not UNSET:
            field_dict["source_locator"] = source_locator
        if write_scope is not UNSET:
            field_dict["write_scope"] = write_scope

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.relationship_freshness import RelationshipFreshness  # noqa: PLC0415
        from ..models.relationship_projection_output_locator_type_0 import RelationshipProjectionOutputLocatorType0  # noqa: PLC0415
        from ..models.relationship_projection_source_locator_type_0 import RelationshipProjectionSourceLocatorType0  # noqa: PLC0415

        d = dict(src_dict)

        def _parse_confidence(data: object) -> float | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(float | None | Unset, data)

        confidence = _parse_confidence(d.pop("confidence", UNSET))

        def _parse_freshness(data: object) -> None | RelationshipFreshness | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                freshness_type_0 = RelationshipFreshness.from_dict(data)

                return freshness_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | RelationshipFreshness | Unset, data)

        freshness = _parse_freshness(d.pop("freshness", UNSET))

        def _parse_output_locator(data: object) -> None | RelationshipProjectionOutputLocatorType0 | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                output_locator_type_0 = RelationshipProjectionOutputLocatorType0.from_dict(data)

                return output_locator_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | RelationshipProjectionOutputLocatorType0 | Unset, data)

        output_locator = _parse_output_locator(d.pop("output_locator", UNSET))

        def _parse_projection_run_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                projection_run_id_type_0 = UUID(data)

                return projection_run_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        projection_run_id = _parse_projection_run_id(d.pop("projection_run_id", UNSET))

        def _parse_projector_id(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        projector_id = _parse_projector_id(d.pop("projector_id", UNSET))

        def _parse_review_status(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        review_status = _parse_review_status(d.pop("review_status", UNSET))

        def _parse_source_asset_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                source_asset_id_type_0 = UUID(data)

                return source_asset_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        source_asset_id = _parse_source_asset_id(d.pop("source_asset_id", UNSET))

        def _parse_source_asset_kind(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        source_asset_kind = _parse_source_asset_kind(d.pop("source_asset_kind", UNSET))

        def _parse_source_locator(data: object) -> None | RelationshipProjectionSourceLocatorType0 | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                source_locator_type_0 = RelationshipProjectionSourceLocatorType0.from_dict(data)

                return source_locator_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | RelationshipProjectionSourceLocatorType0 | Unset, data)

        source_locator = _parse_source_locator(d.pop("source_locator", UNSET))

        def _parse_write_scope(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        write_scope = _parse_write_scope(d.pop("write_scope", UNSET))

        relationship_projection = cls(
            confidence=confidence,
            freshness=freshness,
            output_locator=output_locator,
            projection_run_id=projection_run_id,
            projector_id=projector_id,
            review_status=review_status,
            source_asset_id=source_asset_id,
            source_asset_kind=source_asset_kind,
            source_locator=source_locator,
            write_scope=write_scope,
        )

        relationship_projection.additional_properties = d
        return relationship_projection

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
