from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.relationship_locators_evidence_item import RelationshipLocatorsEvidenceItem
    from ..models.relationship_locators_output_type_0 import RelationshipLocatorsOutputType0
    from ..models.relationship_locators_source_type_0 import RelationshipLocatorsSourceType0


T = TypeVar("T", bound="RelationshipLocators")


@_attrs_define
class RelationshipLocators:
    """
    Attributes:
        evidence (list[RelationshipLocatorsEvidenceItem] | Unset):
        output (None | RelationshipLocatorsOutputType0 | Unset):
        source (None | RelationshipLocatorsSourceType0 | Unset):
    """

    evidence: list[RelationshipLocatorsEvidenceItem] | Unset = UNSET
    output: None | RelationshipLocatorsOutputType0 | Unset = UNSET
    source: None | RelationshipLocatorsSourceType0 | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.relationship_locators_output_type_0 import RelationshipLocatorsOutputType0  # noqa: PLC0415
        from ..models.relationship_locators_source_type_0 import RelationshipLocatorsSourceType0  # noqa: PLC0415

        evidence: list[dict[str, Any]] | Unset = UNSET
        if not isinstance(self.evidence, Unset):
            evidence = []
            for evidence_item_data in self.evidence:
                evidence_item = evidence_item_data.to_dict()
                evidence.append(evidence_item)

        output: dict[str, Any] | None | Unset
        if isinstance(self.output, Unset):
            output = UNSET
        elif isinstance(self.output, RelationshipLocatorsOutputType0):
            output = self.output.to_dict()
        else:
            output = self.output

        source: dict[str, Any] | None | Unset
        if isinstance(self.source, Unset):
            source = UNSET
        elif isinstance(self.source, RelationshipLocatorsSourceType0):
            source = self.source.to_dict()
        else:
            source = self.source

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update({})
        if evidence is not UNSET:
            field_dict["evidence"] = evidence
        if output is not UNSET:
            field_dict["output"] = output
        if source is not UNSET:
            field_dict["source"] = source

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.relationship_locators_evidence_item import RelationshipLocatorsEvidenceItem  # noqa: PLC0415
        from ..models.relationship_locators_output_type_0 import RelationshipLocatorsOutputType0  # noqa: PLC0415
        from ..models.relationship_locators_source_type_0 import RelationshipLocatorsSourceType0  # noqa: PLC0415

        d = dict(src_dict)
        _evidence = d.pop("evidence", UNSET)
        evidence: list[RelationshipLocatorsEvidenceItem] | Unset = UNSET
        if _evidence is not UNSET:
            evidence = []
            for evidence_item_data in _evidence:
                evidence_item = RelationshipLocatorsEvidenceItem.from_dict(evidence_item_data)

                evidence.append(evidence_item)

        def _parse_output(data: object) -> None | RelationshipLocatorsOutputType0 | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                output_type_0 = RelationshipLocatorsOutputType0.from_dict(data)

                return output_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | RelationshipLocatorsOutputType0 | Unset, data)

        output = _parse_output(d.pop("output", UNSET))

        def _parse_source(data: object) -> None | RelationshipLocatorsSourceType0 | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                source_type_0 = RelationshipLocatorsSourceType0.from_dict(data)

                return source_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | RelationshipLocatorsSourceType0 | Unset, data)

        source = _parse_source(d.pop("source", UNSET))

        relationship_locators = cls(
            evidence=evidence,
            output=output,
            source=source,
        )

        relationship_locators.additional_properties = d
        return relationship_locators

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
