from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.entity_resolution_decision_read_candidate_entity_snapshot import (
        EntityResolutionDecisionReadCandidateEntitySnapshot,
    )
    from ..models.entity_resolution_decision_read_evidence_type_0 import EntityResolutionDecisionReadEvidenceType0
    from ..models.entity_resolution_decision_read_prediction_metadata import (
        EntityResolutionDecisionReadPredictionMetadata,
    )
    from ..models.entity_resolution_decision_read_source_entity_snapshot import (
        EntityResolutionDecisionReadSourceEntitySnapshot,
    )


T = TypeVar("T", bound="EntityResolutionDecisionRead")


@_attrs_define
class EntityResolutionDecisionRead:
    """
    Attributes:
        candidate_entity_id (None | UUID):
        candidate_entity_snapshot (EntityResolutionDecisionReadCandidateEntitySnapshot):
        created_at (datetime.datetime):
        decided_at (datetime.datetime | None):
        decided_by (None | UUID):
        decision_note (None | str):
        entity_type_name (str):
        evidence_label (str):
        evidence_value (str):
        id (UUID):
        pair_key (str):
        predicted_confidence (float | None):
        predicted_outcome (None | str):
        prediction_metadata (EntityResolutionDecisionReadPredictionMetadata):
        project_id (UUID):
        proposed_by_run_id (None | UUID):
        proposed_by_run_node_id (None | UUID):
        protected (bool):
        resolution_disposition (None | str):
        resolved_outcome (None | str):
        retired_entity_id (None | UUID):
        source_entity_id (None | UUID):
        source_entity_snapshot (EntityResolutionDecisionReadSourceEntitySnapshot):
        source_kind (str):
        status (str):
        tenant_id (None | UUID):
        updated_at (datetime.datetime):
        winner_entity_id (None | UUID):
        action (None | str | Unset):
        candidate_id (None | Unset | UUID):
        candidate_source_kind (None | str | Unset):
        contract_id (None | Unset | UUID):
        contract_version (int | None | Unset):
        decided_via (None | str | Unset):
        evidence (EntityResolutionDecisionReadEvidenceType0 | None | Unset):
        explanation (None | str | Unset):
        reversible (bool | Unset):  Default: False.
        score (float | None | Unset):
    """

    candidate_entity_id: None | UUID
    candidate_entity_snapshot: EntityResolutionDecisionReadCandidateEntitySnapshot
    created_at: datetime.datetime
    decided_at: datetime.datetime | None
    decided_by: None | UUID
    decision_note: None | str
    entity_type_name: str
    evidence_label: str
    evidence_value: str
    id: UUID
    pair_key: str
    predicted_confidence: float | None
    predicted_outcome: None | str
    prediction_metadata: EntityResolutionDecisionReadPredictionMetadata
    project_id: UUID
    proposed_by_run_id: None | UUID
    proposed_by_run_node_id: None | UUID
    protected: bool
    resolution_disposition: None | str
    resolved_outcome: None | str
    retired_entity_id: None | UUID
    source_entity_id: None | UUID
    source_entity_snapshot: EntityResolutionDecisionReadSourceEntitySnapshot
    source_kind: str
    status: str
    tenant_id: None | UUID
    updated_at: datetime.datetime
    winner_entity_id: None | UUID
    action: None | str | Unset = UNSET
    candidate_id: None | Unset | UUID = UNSET
    candidate_source_kind: None | str | Unset = UNSET
    contract_id: None | Unset | UUID = UNSET
    contract_version: int | None | Unset = UNSET
    decided_via: None | str | Unset = UNSET
    evidence: EntityResolutionDecisionReadEvidenceType0 | None | Unset = UNSET
    explanation: None | str | Unset = UNSET
    reversible: bool | Unset = False
    score: float | None | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.entity_resolution_decision_read_evidence_type_0 import EntityResolutionDecisionReadEvidenceType0  # noqa: PLC0415

        candidate_entity_id: None | str
        if isinstance(self.candidate_entity_id, UUID):
            candidate_entity_id = str(self.candidate_entity_id)
        else:
            candidate_entity_id = self.candidate_entity_id

        candidate_entity_snapshot = self.candidate_entity_snapshot.to_dict()

        created_at = self.created_at.isoformat()

        decided_at: None | str
        if isinstance(self.decided_at, datetime.datetime):
            decided_at = self.decided_at.isoformat()
        else:
            decided_at = self.decided_at

        decided_by: None | str
        if isinstance(self.decided_by, UUID):
            decided_by = str(self.decided_by)
        else:
            decided_by = self.decided_by

        decision_note: None | str
        decision_note = self.decision_note

        entity_type_name = self.entity_type_name

        evidence_label = self.evidence_label

        evidence_value = self.evidence_value

        id = str(self.id)

        pair_key = self.pair_key

        predicted_confidence: float | None
        predicted_confidence = self.predicted_confidence

        predicted_outcome: None | str
        predicted_outcome = self.predicted_outcome

        prediction_metadata = self.prediction_metadata.to_dict()

        project_id = str(self.project_id)

        proposed_by_run_id: None | str
        if isinstance(self.proposed_by_run_id, UUID):
            proposed_by_run_id = str(self.proposed_by_run_id)
        else:
            proposed_by_run_id = self.proposed_by_run_id

        proposed_by_run_node_id: None | str
        if isinstance(self.proposed_by_run_node_id, UUID):
            proposed_by_run_node_id = str(self.proposed_by_run_node_id)
        else:
            proposed_by_run_node_id = self.proposed_by_run_node_id

        protected = self.protected

        resolution_disposition: None | str
        resolution_disposition = self.resolution_disposition

        resolved_outcome: None | str
        resolved_outcome = self.resolved_outcome

        retired_entity_id: None | str
        if isinstance(self.retired_entity_id, UUID):
            retired_entity_id = str(self.retired_entity_id)
        else:
            retired_entity_id = self.retired_entity_id

        source_entity_id: None | str
        if isinstance(self.source_entity_id, UUID):
            source_entity_id = str(self.source_entity_id)
        else:
            source_entity_id = self.source_entity_id

        source_entity_snapshot = self.source_entity_snapshot.to_dict()

        source_kind = self.source_kind

        status = self.status

        tenant_id: None | str
        if isinstance(self.tenant_id, UUID):
            tenant_id = str(self.tenant_id)
        else:
            tenant_id = self.tenant_id

        updated_at = self.updated_at.isoformat()

        winner_entity_id: None | str
        if isinstance(self.winner_entity_id, UUID):
            winner_entity_id = str(self.winner_entity_id)
        else:
            winner_entity_id = self.winner_entity_id

        action: None | str | Unset
        if isinstance(self.action, Unset):
            action = UNSET
        else:
            action = self.action

        candidate_id: None | str | Unset
        if isinstance(self.candidate_id, Unset):
            candidate_id = UNSET
        elif isinstance(self.candidate_id, UUID):
            candidate_id = str(self.candidate_id)
        else:
            candidate_id = self.candidate_id

        candidate_source_kind: None | str | Unset
        if isinstance(self.candidate_source_kind, Unset):
            candidate_source_kind = UNSET
        else:
            candidate_source_kind = self.candidate_source_kind

        contract_id: None | str | Unset
        if isinstance(self.contract_id, Unset):
            contract_id = UNSET
        elif isinstance(self.contract_id, UUID):
            contract_id = str(self.contract_id)
        else:
            contract_id = self.contract_id

        contract_version: int | None | Unset
        if isinstance(self.contract_version, Unset):
            contract_version = UNSET
        else:
            contract_version = self.contract_version

        decided_via: None | str | Unset
        if isinstance(self.decided_via, Unset):
            decided_via = UNSET
        else:
            decided_via = self.decided_via

        evidence: dict[str, Any] | None | Unset
        if isinstance(self.evidence, Unset):
            evidence = UNSET
        elif isinstance(self.evidence, EntityResolutionDecisionReadEvidenceType0):
            evidence = self.evidence.to_dict()
        else:
            evidence = self.evidence

        explanation: None | str | Unset
        if isinstance(self.explanation, Unset):
            explanation = UNSET
        else:
            explanation = self.explanation

        reversible = self.reversible

        score: float | None | Unset
        if isinstance(self.score, Unset):
            score = UNSET
        else:
            score = self.score

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "candidate_entity_id": candidate_entity_id,
                "candidate_entity_snapshot": candidate_entity_snapshot,
                "created_at": created_at,
                "decided_at": decided_at,
                "decided_by": decided_by,
                "decision_note": decision_note,
                "entity_type_name": entity_type_name,
                "evidence_label": evidence_label,
                "evidence_value": evidence_value,
                "id": id,
                "pair_key": pair_key,
                "predicted_confidence": predicted_confidence,
                "predicted_outcome": predicted_outcome,
                "prediction_metadata": prediction_metadata,
                "project_id": project_id,
                "proposed_by_run_id": proposed_by_run_id,
                "proposed_by_run_node_id": proposed_by_run_node_id,
                "protected": protected,
                "resolution_disposition": resolution_disposition,
                "resolved_outcome": resolved_outcome,
                "retired_entity_id": retired_entity_id,
                "source_entity_id": source_entity_id,
                "source_entity_snapshot": source_entity_snapshot,
                "source_kind": source_kind,
                "status": status,
                "tenant_id": tenant_id,
                "updated_at": updated_at,
                "winner_entity_id": winner_entity_id,
            }
        )
        if action is not UNSET:
            field_dict["action"] = action
        if candidate_id is not UNSET:
            field_dict["candidate_id"] = candidate_id
        if candidate_source_kind is not UNSET:
            field_dict["candidate_source_kind"] = candidate_source_kind
        if contract_id is not UNSET:
            field_dict["contract_id"] = contract_id
        if contract_version is not UNSET:
            field_dict["contract_version"] = contract_version
        if decided_via is not UNSET:
            field_dict["decided_via"] = decided_via
        if evidence is not UNSET:
            field_dict["evidence"] = evidence
        if explanation is not UNSET:
            field_dict["explanation"] = explanation
        if reversible is not UNSET:
            field_dict["reversible"] = reversible
        if score is not UNSET:
            field_dict["score"] = score

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.entity_resolution_decision_read_candidate_entity_snapshot import (
            EntityResolutionDecisionReadCandidateEntitySnapshot,  # noqa: PLC0415
        )
        from ..models.entity_resolution_decision_read_evidence_type_0 import EntityResolutionDecisionReadEvidenceType0  # noqa: PLC0415
        from ..models.entity_resolution_decision_read_prediction_metadata import (
            EntityResolutionDecisionReadPredictionMetadata,  # noqa: PLC0415
        )
        from ..models.entity_resolution_decision_read_source_entity_snapshot import (
            EntityResolutionDecisionReadSourceEntitySnapshot,  # noqa: PLC0415
        )

        d = dict(src_dict)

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

        candidate_entity_snapshot = EntityResolutionDecisionReadCandidateEntitySnapshot.from_dict(
            d.pop("candidate_entity_snapshot")
        )

        created_at = datetime.datetime.fromisoformat(d.pop("created_at"))

        def _parse_decided_at(data: object) -> datetime.datetime | None:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                decided_at_type_0 = datetime.datetime.fromisoformat(data)

                return decided_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None, data)

        decided_at = _parse_decided_at(d.pop("decided_at"))

        def _parse_decided_by(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                decided_by_type_0 = UUID(data)

                return decided_by_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        decided_by = _parse_decided_by(d.pop("decided_by"))

        def _parse_decision_note(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        decision_note = _parse_decision_note(d.pop("decision_note"))

        entity_type_name = d.pop("entity_type_name")

        evidence_label = d.pop("evidence_label")

        evidence_value = d.pop("evidence_value")

        id = UUID(d.pop("id"))

        pair_key = d.pop("pair_key")

        def _parse_predicted_confidence(data: object) -> float | None:
            if data is None:
                return data
            return cast(float | None, data)

        predicted_confidence = _parse_predicted_confidence(d.pop("predicted_confidence"))

        def _parse_predicted_outcome(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        predicted_outcome = _parse_predicted_outcome(d.pop("predicted_outcome"))

        prediction_metadata = EntityResolutionDecisionReadPredictionMetadata.from_dict(d.pop("prediction_metadata"))

        project_id = UUID(d.pop("project_id"))

        def _parse_proposed_by_run_id(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                proposed_by_run_id_type_0 = UUID(data)

                return proposed_by_run_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        proposed_by_run_id = _parse_proposed_by_run_id(d.pop("proposed_by_run_id"))

        def _parse_proposed_by_run_node_id(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                proposed_by_run_node_id_type_0 = UUID(data)

                return proposed_by_run_node_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        proposed_by_run_node_id = _parse_proposed_by_run_node_id(d.pop("proposed_by_run_node_id"))

        protected = d.pop("protected")

        def _parse_resolution_disposition(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        resolution_disposition = _parse_resolution_disposition(d.pop("resolution_disposition"))

        def _parse_resolved_outcome(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        resolved_outcome = _parse_resolved_outcome(d.pop("resolved_outcome"))

        def _parse_retired_entity_id(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                retired_entity_id_type_0 = UUID(data)

                return retired_entity_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        retired_entity_id = _parse_retired_entity_id(d.pop("retired_entity_id"))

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

        source_entity_snapshot = EntityResolutionDecisionReadSourceEntitySnapshot.from_dict(
            d.pop("source_entity_snapshot")
        )

        source_kind = d.pop("source_kind")

        status = d.pop("status")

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

        def _parse_winner_entity_id(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                winner_entity_id_type_0 = UUID(data)

                return winner_entity_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        winner_entity_id = _parse_winner_entity_id(d.pop("winner_entity_id"))

        def _parse_action(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        action = _parse_action(d.pop("action", UNSET))

        def _parse_candidate_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                candidate_id_type_0 = UUID(data)

                return candidate_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        candidate_id = _parse_candidate_id(d.pop("candidate_id", UNSET))

        def _parse_candidate_source_kind(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        candidate_source_kind = _parse_candidate_source_kind(d.pop("candidate_source_kind", UNSET))

        def _parse_contract_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                contract_id_type_0 = UUID(data)

                return contract_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        contract_id = _parse_contract_id(d.pop("contract_id", UNSET))

        def _parse_contract_version(data: object) -> int | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(int | None | Unset, data)

        contract_version = _parse_contract_version(d.pop("contract_version", UNSET))

        def _parse_decided_via(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        decided_via = _parse_decided_via(d.pop("decided_via", UNSET))

        def _parse_evidence(data: object) -> EntityResolutionDecisionReadEvidenceType0 | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                evidence_type_0 = EntityResolutionDecisionReadEvidenceType0.from_dict(data)

                return evidence_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(EntityResolutionDecisionReadEvidenceType0 | None | Unset, data)

        evidence = _parse_evidence(d.pop("evidence", UNSET))

        def _parse_explanation(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        explanation = _parse_explanation(d.pop("explanation", UNSET))

        reversible = d.pop("reversible", UNSET)

        def _parse_score(data: object) -> float | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(float | None | Unset, data)

        score = _parse_score(d.pop("score", UNSET))

        entity_resolution_decision_read = cls(
            candidate_entity_id=candidate_entity_id,
            candidate_entity_snapshot=candidate_entity_snapshot,
            created_at=created_at,
            decided_at=decided_at,
            decided_by=decided_by,
            decision_note=decision_note,
            entity_type_name=entity_type_name,
            evidence_label=evidence_label,
            evidence_value=evidence_value,
            id=id,
            pair_key=pair_key,
            predicted_confidence=predicted_confidence,
            predicted_outcome=predicted_outcome,
            prediction_metadata=prediction_metadata,
            project_id=project_id,
            proposed_by_run_id=proposed_by_run_id,
            proposed_by_run_node_id=proposed_by_run_node_id,
            protected=protected,
            resolution_disposition=resolution_disposition,
            resolved_outcome=resolved_outcome,
            retired_entity_id=retired_entity_id,
            source_entity_id=source_entity_id,
            source_entity_snapshot=source_entity_snapshot,
            source_kind=source_kind,
            status=status,
            tenant_id=tenant_id,
            updated_at=updated_at,
            winner_entity_id=winner_entity_id,
            action=action,
            candidate_id=candidate_id,
            candidate_source_kind=candidate_source_kind,
            contract_id=contract_id,
            contract_version=contract_version,
            decided_via=decided_via,
            evidence=evidence,
            explanation=explanation,
            reversible=reversible,
            score=score,
        )

        entity_resolution_decision_read.additional_properties = d
        return entity_resolution_decision_read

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
