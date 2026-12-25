from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

if TYPE_CHECKING:
    from ..models.entity_resolution_candidate_read_evidence import EntityResolutionCandidateReadEvidence


T = TypeVar("T", bound="EntityResolutionCandidateRead")


@_attrs_define
class EntityResolutionCandidateRead:
    """
    Attributes:
        action (str):
        candidate_entity_id (None | UUID):
        contract_id (UUID):
        contract_version (int):
        created_at (datetime.datetime):
        decision_id (None | UUID):
        entity_type_name (str):
        evidence (EntityResolutionCandidateReadEvidence):
        explanation (str):
        id (UUID):
        pair_key (str):
        project_id (UUID):
        run_id (UUID):
        score (float):
        source_entity_id (None | UUID):
        source_kind (str):
        tenant_id (None | UUID):
        updated_at (datetime.datetime):
    """

    action: str
    candidate_entity_id: None | UUID
    contract_id: UUID
    contract_version: int
    created_at: datetime.datetime
    decision_id: None | UUID
    entity_type_name: str
    evidence: EntityResolutionCandidateReadEvidence
    explanation: str
    id: UUID
    pair_key: str
    project_id: UUID
    run_id: UUID
    score: float
    source_entity_id: None | UUID
    source_kind: str
    tenant_id: None | UUID
    updated_at: datetime.datetime
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        action = self.action

        candidate_entity_id: None | str
        if isinstance(self.candidate_entity_id, UUID):
            candidate_entity_id = str(self.candidate_entity_id)
        else:
            candidate_entity_id = self.candidate_entity_id

        contract_id = str(self.contract_id)

        contract_version = self.contract_version

        created_at = self.created_at.isoformat()

        decision_id: None | str
        if isinstance(self.decision_id, UUID):
            decision_id = str(self.decision_id)
        else:
            decision_id = self.decision_id

        entity_type_name = self.entity_type_name

        evidence = self.evidence.to_dict()

        explanation = self.explanation

        id = str(self.id)

        pair_key = self.pair_key

        project_id = str(self.project_id)

        run_id = str(self.run_id)

        score = self.score

        source_entity_id: None | str
        if isinstance(self.source_entity_id, UUID):
            source_entity_id = str(self.source_entity_id)
        else:
            source_entity_id = self.source_entity_id

        source_kind = self.source_kind

        tenant_id: None | str
        if isinstance(self.tenant_id, UUID):
            tenant_id = str(self.tenant_id)
        else:
            tenant_id = self.tenant_id

        updated_at = self.updated_at.isoformat()

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "action": action,
                "candidate_entity_id": candidate_entity_id,
                "contract_id": contract_id,
                "contract_version": contract_version,
                "created_at": created_at,
                "decision_id": decision_id,
                "entity_type_name": entity_type_name,
                "evidence": evidence,
                "explanation": explanation,
                "id": id,
                "pair_key": pair_key,
                "project_id": project_id,
                "run_id": run_id,
                "score": score,
                "source_entity_id": source_entity_id,
                "source_kind": source_kind,
                "tenant_id": tenant_id,
                "updated_at": updated_at,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.entity_resolution_candidate_read_evidence import EntityResolutionCandidateReadEvidence  # noqa: PLC0415

        d = dict(src_dict)
        action = d.pop("action")

        def _parse_candidate_entity_id(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                candidate_entity_id_type_0 = UUID(data)

                return candidate_entity_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        candidate_entity_id = _parse_candidate_entity_id(d.pop("candidate_entity_id"))

        contract_id = UUID(d.pop("contract_id"))

        contract_version = d.pop("contract_version")

        created_at = datetime.datetime.fromisoformat(d.pop("created_at"))

        def _parse_decision_id(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                decision_id_type_0 = UUID(data)

                return decision_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        decision_id = _parse_decision_id(d.pop("decision_id"))

        entity_type_name = d.pop("entity_type_name")

        evidence = EntityResolutionCandidateReadEvidence.from_dict(d.pop("evidence"))

        explanation = d.pop("explanation")

        id = UUID(d.pop("id"))

        pair_key = d.pop("pair_key")

        project_id = UUID(d.pop("project_id"))

        run_id = UUID(d.pop("run_id"))

        score = d.pop("score")

        def _parse_source_entity_id(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                source_entity_id_type_0 = UUID(data)

                return source_entity_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        source_entity_id = _parse_source_entity_id(d.pop("source_entity_id"))

        source_kind = d.pop("source_kind")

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

        entity_resolution_candidate_read = cls(
            action=action,
            candidate_entity_id=candidate_entity_id,
            contract_id=contract_id,
            contract_version=contract_version,
            created_at=created_at,
            decision_id=decision_id,
            entity_type_name=entity_type_name,
            evidence=evidence,
            explanation=explanation,
            id=id,
            pair_key=pair_key,
            project_id=project_id,
            run_id=run_id,
            score=score,
            source_entity_id=source_entity_id,
            source_kind=source_kind,
            tenant_id=tenant_id,
            updated_at=updated_at,
        )

        entity_resolution_candidate_read.additional_properties = d
        return entity_resolution_candidate_read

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
