from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.relationship_detail_properties import RelationshipDetailProperties
    from ..models.relationship_endpoint_brief import RelationshipEndpointBrief
    from ..models.relationship_evidence_item import RelationshipEvidenceItem
    from ..models.relationship_freshness import RelationshipFreshness
    from ..models.relationship_lineage import RelationshipLineage
    from ..models.relationship_locators import RelationshipLocators
    from ..models.relationship_projection import RelationshipProjection
    from ..models.relationship_proposal import RelationshipProposal
    from ..models.relationship_review import RelationshipReview
    from ..models.relationship_review_summary import RelationshipReviewSummary
    from ..models.relationship_source import RelationshipSource


T = TypeVar("T", bound="RelationshipDetail")


@_attrs_define
class RelationshipDetail:
    """``GET /ontology/relationships/{relationship_id}``: the record plus review detail.

    Attributes:
        contributions (list[RelationshipEvidenceItem]): The same items as evidence.
        from_entity_id (UUID): Canonical source entity id.
        id (UUID):
        projection (RelationshipProjection): Where the relationship was projected from, flattened for the detail read.
        proposals (list[RelationshipProposal]): The same items as review.proposals (newest 25).
        review_summary (RelationshipReviewSummary):
        to_entity_id (UUID): Canonical target entity id.
        confidence (float | None | Unset):
        evidence (list[RelationshipEvidenceItem] | Unset):
        evidence_count (int | Unset):  Default: 0.
        freshness (None | RelationshipFreshness | Unset):
        from_entity (None | RelationshipEndpointBrief | Unset): null when that endpoint is unreadable.
        lineage (None | RelationshipLineage | Unset):
        locators (None | RelationshipLocators | Unset):
        properties (RelationshipDetailProperties | Unset): Caller-defined; deliberately untyped.
        raw_from_entity_id (None | Unset | UUID): Pre-merge source id, present only when it differs from canonical.
        raw_to_entity_id (None | Unset | UUID): Pre-merge target id, present only when it differs from canonical.
        relationship_type (None | str | Unset): Relationship kind.
        review (None | RelationshipReview | Unset):
        review_status (None | str | Unset):
        source (None | RelationshipSource | Unset):
        source_kind (None | str | Unset):
        to_entity (None | RelationshipEndpointBrief | Unset): null when that endpoint is unreadable.
        valid_from (datetime.datetime | None | Unset):
        valid_to (datetime.datetime | None | Unset): null means still valid.
    """

    contributions: list[RelationshipEvidenceItem]
    from_entity_id: UUID
    id: UUID
    projection: RelationshipProjection
    proposals: list[RelationshipProposal]
    review_summary: RelationshipReviewSummary
    to_entity_id: UUID
    confidence: float | None | Unset = UNSET
    evidence: list[RelationshipEvidenceItem] | Unset = UNSET
    evidence_count: int | Unset = 0
    freshness: None | RelationshipFreshness | Unset = UNSET
    from_entity: None | RelationshipEndpointBrief | Unset = UNSET
    lineage: None | RelationshipLineage | Unset = UNSET
    locators: None | RelationshipLocators | Unset = UNSET
    properties: RelationshipDetailProperties | Unset = UNSET
    raw_from_entity_id: None | Unset | UUID = UNSET
    raw_to_entity_id: None | Unset | UUID = UNSET
    relationship_type: None | str | Unset = UNSET
    review: None | RelationshipReview | Unset = UNSET
    review_status: None | str | Unset = UNSET
    source: None | RelationshipSource | Unset = UNSET
    source_kind: None | str | Unset = UNSET
    to_entity: None | RelationshipEndpointBrief | Unset = UNSET
    valid_from: datetime.datetime | None | Unset = UNSET
    valid_to: datetime.datetime | None | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.relationship_endpoint_brief import RelationshipEndpointBrief  # noqa: PLC0415
        from ..models.relationship_freshness import RelationshipFreshness  # noqa: PLC0415
        from ..models.relationship_lineage import RelationshipLineage  # noqa: PLC0415
        from ..models.relationship_locators import RelationshipLocators  # noqa: PLC0415
        from ..models.relationship_review import RelationshipReview  # noqa: PLC0415
        from ..models.relationship_source import RelationshipSource  # noqa: PLC0415

        contributions = []
        for contributions_item_data in self.contributions:
            contributions_item = contributions_item_data.to_dict()
            contributions.append(contributions_item)

        from_entity_id = str(self.from_entity_id)

        id = str(self.id)

        projection = self.projection.to_dict()

        proposals = []
        for proposals_item_data in self.proposals:
            proposals_item = proposals_item_data.to_dict()
            proposals.append(proposals_item)

        review_summary = self.review_summary.to_dict()

        to_entity_id = str(self.to_entity_id)

        confidence: float | None | Unset
        if isinstance(self.confidence, Unset):
            confidence = UNSET
        else:
            confidence = self.confidence

        evidence: list[dict[str, Any]] | Unset = UNSET
        if not isinstance(self.evidence, Unset):
            evidence = []
            for evidence_item_data in self.evidence:
                evidence_item = evidence_item_data.to_dict()
                evidence.append(evidence_item)

        evidence_count = self.evidence_count

        freshness: dict[str, Any] | None | Unset
        if isinstance(self.freshness, Unset):
            freshness = UNSET
        elif isinstance(self.freshness, RelationshipFreshness):
            freshness = self.freshness.to_dict()
        else:
            freshness = self.freshness

        from_entity: dict[str, Any] | None | Unset
        if isinstance(self.from_entity, Unset):
            from_entity = UNSET
        elif isinstance(self.from_entity, RelationshipEndpointBrief):
            from_entity = self.from_entity.to_dict()
        else:
            from_entity = self.from_entity

        lineage: dict[str, Any] | None | Unset
        if isinstance(self.lineage, Unset):
            lineage = UNSET
        elif isinstance(self.lineage, RelationshipLineage):
            lineage = self.lineage.to_dict()
        else:
            lineage = self.lineage

        locators: dict[str, Any] | None | Unset
        if isinstance(self.locators, Unset):
            locators = UNSET
        elif isinstance(self.locators, RelationshipLocators):
            locators = self.locators.to_dict()
        else:
            locators = self.locators

        properties: dict[str, Any] | Unset = UNSET
        if not isinstance(self.properties, Unset):
            properties = self.properties.to_dict()

        raw_from_entity_id: None | str | Unset
        if isinstance(self.raw_from_entity_id, Unset):
            raw_from_entity_id = UNSET
        elif isinstance(self.raw_from_entity_id, UUID):
            raw_from_entity_id = str(self.raw_from_entity_id)
        else:
            raw_from_entity_id = self.raw_from_entity_id

        raw_to_entity_id: None | str | Unset
        if isinstance(self.raw_to_entity_id, Unset):
            raw_to_entity_id = UNSET
        elif isinstance(self.raw_to_entity_id, UUID):
            raw_to_entity_id = str(self.raw_to_entity_id)
        else:
            raw_to_entity_id = self.raw_to_entity_id

        relationship_type: None | str | Unset
        if isinstance(self.relationship_type, Unset):
            relationship_type = UNSET
        else:
            relationship_type = self.relationship_type

        review: dict[str, Any] | None | Unset
        if isinstance(self.review, Unset):
            review = UNSET
        elif isinstance(self.review, RelationshipReview):
            review = self.review.to_dict()
        else:
            review = self.review

        review_status: None | str | Unset
        if isinstance(self.review_status, Unset):
            review_status = UNSET
        else:
            review_status = self.review_status

        source: dict[str, Any] | None | Unset
        if isinstance(self.source, Unset):
            source = UNSET
        elif isinstance(self.source, RelationshipSource):
            source = self.source.to_dict()
        else:
            source = self.source

        source_kind: None | str | Unset
        if isinstance(self.source_kind, Unset):
            source_kind = UNSET
        else:
            source_kind = self.source_kind

        to_entity: dict[str, Any] | None | Unset
        if isinstance(self.to_entity, Unset):
            to_entity = UNSET
        elif isinstance(self.to_entity, RelationshipEndpointBrief):
            to_entity = self.to_entity.to_dict()
        else:
            to_entity = self.to_entity

        valid_from: None | str | Unset
        if isinstance(self.valid_from, Unset):
            valid_from = UNSET
        elif isinstance(self.valid_from, datetime.datetime):
            valid_from = self.valid_from.isoformat()
        else:
            valid_from = self.valid_from

        valid_to: None | str | Unset
        if isinstance(self.valid_to, Unset):
            valid_to = UNSET
        elif isinstance(self.valid_to, datetime.datetime):
            valid_to = self.valid_to.isoformat()
        else:
            valid_to = self.valid_to

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "contributions": contributions,
                "from_entity_id": from_entity_id,
                "id": id,
                "projection": projection,
                "proposals": proposals,
                "review_summary": review_summary,
                "to_entity_id": to_entity_id,
            }
        )
        if confidence is not UNSET:
            field_dict["confidence"] = confidence
        if evidence is not UNSET:
            field_dict["evidence"] = evidence
        if evidence_count is not UNSET:
            field_dict["evidence_count"] = evidence_count
        if freshness is not UNSET:
            field_dict["freshness"] = freshness
        if from_entity is not UNSET:
            field_dict["from_entity"] = from_entity
        if lineage is not UNSET:
            field_dict["lineage"] = lineage
        if locators is not UNSET:
            field_dict["locators"] = locators
        if properties is not UNSET:
            field_dict["properties"] = properties
        if raw_from_entity_id is not UNSET:
            field_dict["raw_from_entity_id"] = raw_from_entity_id
        if raw_to_entity_id is not UNSET:
            field_dict["raw_to_entity_id"] = raw_to_entity_id
        if relationship_type is not UNSET:
            field_dict["relationship_type"] = relationship_type
        if review is not UNSET:
            field_dict["review"] = review
        if review_status is not UNSET:
            field_dict["review_status"] = review_status
        if source is not UNSET:
            field_dict["source"] = source
        if source_kind is not UNSET:
            field_dict["source_kind"] = source_kind
        if to_entity is not UNSET:
            field_dict["to_entity"] = to_entity
        if valid_from is not UNSET:
            field_dict["valid_from"] = valid_from
        if valid_to is not UNSET:
            field_dict["valid_to"] = valid_to

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.relationship_detail_properties import RelationshipDetailProperties  # noqa: PLC0415
        from ..models.relationship_endpoint_brief import RelationshipEndpointBrief  # noqa: PLC0415
        from ..models.relationship_evidence_item import RelationshipEvidenceItem  # noqa: PLC0415
        from ..models.relationship_freshness import RelationshipFreshness  # noqa: PLC0415
        from ..models.relationship_lineage import RelationshipLineage  # noqa: PLC0415
        from ..models.relationship_locators import RelationshipLocators  # noqa: PLC0415
        from ..models.relationship_projection import RelationshipProjection  # noqa: PLC0415
        from ..models.relationship_proposal import RelationshipProposal  # noqa: PLC0415
        from ..models.relationship_review import RelationshipReview  # noqa: PLC0415
        from ..models.relationship_review_summary import RelationshipReviewSummary  # noqa: PLC0415
        from ..models.relationship_source import RelationshipSource  # noqa: PLC0415

        d = dict(src_dict)
        contributions = []
        _contributions = d.pop("contributions")
        for contributions_item_data in _contributions:
            contributions_item = RelationshipEvidenceItem.from_dict(contributions_item_data)

            contributions.append(contributions_item)

        from_entity_id = UUID(d.pop("from_entity_id"))

        id = UUID(d.pop("id"))

        projection = RelationshipProjection.from_dict(d.pop("projection"))

        proposals = []
        _proposals = d.pop("proposals")
        for proposals_item_data in _proposals:
            proposals_item = RelationshipProposal.from_dict(proposals_item_data)

            proposals.append(proposals_item)

        review_summary = RelationshipReviewSummary.from_dict(d.pop("review_summary"))

        to_entity_id = UUID(d.pop("to_entity_id"))

        def _parse_confidence(data: object) -> float | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(float | None | Unset, data)

        confidence = _parse_confidence(d.pop("confidence", UNSET))

        _evidence = d.pop("evidence", UNSET)
        evidence: list[RelationshipEvidenceItem] | Unset = UNSET
        if _evidence is not UNSET:
            evidence = []
            for evidence_item_data in _evidence:
                evidence_item = RelationshipEvidenceItem.from_dict(evidence_item_data)

                evidence.append(evidence_item)

        evidence_count = d.pop("evidence_count", UNSET)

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

        def _parse_from_entity(data: object) -> None | RelationshipEndpointBrief | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                from_entity_type_0 = RelationshipEndpointBrief.from_dict(data)

                return from_entity_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | RelationshipEndpointBrief | Unset, data)

        from_entity = _parse_from_entity(d.pop("from_entity", UNSET))

        def _parse_lineage(data: object) -> None | RelationshipLineage | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                lineage_type_0 = RelationshipLineage.from_dict(data)

                return lineage_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | RelationshipLineage | Unset, data)

        lineage = _parse_lineage(d.pop("lineage", UNSET))

        def _parse_locators(data: object) -> None | RelationshipLocators | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                locators_type_0 = RelationshipLocators.from_dict(data)

                return locators_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | RelationshipLocators | Unset, data)

        locators = _parse_locators(d.pop("locators", UNSET))

        _properties = d.pop("properties", UNSET)
        properties: RelationshipDetailProperties | Unset
        if isinstance(_properties, Unset):
            properties = UNSET
        else:
            properties = RelationshipDetailProperties.from_dict(_properties)

        def _parse_raw_from_entity_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                raw_from_entity_id_type_0 = UUID(data)

                return raw_from_entity_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        raw_from_entity_id = _parse_raw_from_entity_id(d.pop("raw_from_entity_id", UNSET))

        def _parse_raw_to_entity_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                raw_to_entity_id_type_0 = UUID(data)

                return raw_to_entity_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        raw_to_entity_id = _parse_raw_to_entity_id(d.pop("raw_to_entity_id", UNSET))

        def _parse_relationship_type(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        relationship_type = _parse_relationship_type(d.pop("relationship_type", UNSET))

        def _parse_review(data: object) -> None | RelationshipReview | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                review_type_0 = RelationshipReview.from_dict(data)

                return review_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | RelationshipReview | Unset, data)

        review = _parse_review(d.pop("review", UNSET))

        def _parse_review_status(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        review_status = _parse_review_status(d.pop("review_status", UNSET))

        def _parse_source(data: object) -> None | RelationshipSource | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                source_type_0 = RelationshipSource.from_dict(data)

                return source_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | RelationshipSource | Unset, data)

        source = _parse_source(d.pop("source", UNSET))

        def _parse_source_kind(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        source_kind = _parse_source_kind(d.pop("source_kind", UNSET))

        def _parse_to_entity(data: object) -> None | RelationshipEndpointBrief | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                to_entity_type_0 = RelationshipEndpointBrief.from_dict(data)

                return to_entity_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | RelationshipEndpointBrief | Unset, data)

        to_entity = _parse_to_entity(d.pop("to_entity", UNSET))

        def _parse_valid_from(data: object) -> datetime.datetime | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                valid_from_type_0 = datetime.datetime.fromisoformat(data)

                return valid_from_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None | Unset, data)

        valid_from = _parse_valid_from(d.pop("valid_from", UNSET))

        def _parse_valid_to(data: object) -> datetime.datetime | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                valid_to_type_0 = datetime.datetime.fromisoformat(data)

                return valid_to_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None | Unset, data)

        valid_to = _parse_valid_to(d.pop("valid_to", UNSET))

        relationship_detail = cls(
            contributions=contributions,
            from_entity_id=from_entity_id,
            id=id,
            projection=projection,
            proposals=proposals,
            review_summary=review_summary,
            to_entity_id=to_entity_id,
            confidence=confidence,
            evidence=evidence,
            evidence_count=evidence_count,
            freshness=freshness,
            from_entity=from_entity,
            lineage=lineage,
            locators=locators,
            properties=properties,
            raw_from_entity_id=raw_from_entity_id,
            raw_to_entity_id=raw_to_entity_id,
            relationship_type=relationship_type,
            review=review,
            review_status=review_status,
            source=source,
            source_kind=source_kind,
            to_entity=to_entity,
            valid_from=valid_from,
            valid_to=valid_to,
        )

        relationship_detail.additional_properties = d
        return relationship_detail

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
