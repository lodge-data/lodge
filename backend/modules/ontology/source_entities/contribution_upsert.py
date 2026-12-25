"""Create/refresh a source-level entity contribution row."""

from __future__ import annotations

import uuid
from typing import Any, Mapping

from sqlmodel import Session, col, select

from backend.models.knowledge.ontology_entity_contributions import OntologyEntityContribution
from backend.modules.asset_locators import validate_asset_locator
from backend.modules.ontology.projection.contract import (
    ProjectionContractError,
    ProjectionEnvelope,
    generated_entity_projection_column_values,
    require_projection_envelope,
)
from backend.modules.ontology.source_entities.contribution_helpers import (
    CONTRIBUTION_STATUS_EXTRACTED,
    MAX_ENTITY_NAME_LENGTH,
    MAX_ENTITY_TYPE_LENGTH,
    _entity_output_properties,
    _nonempty,
    _trim,
)


def upsert_source_entity_contribution(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    contribution_key: str,
    extractor_id: str,
    entity_type: str,
    entity_name: str,
    entity_properties: Mapping[str, Any] | None,
    evidence_text: str | None,
    evidence_locator: Mapping[str, Any] | None,
    projection_envelope: ProjectionEnvelope | None,
) -> OntologyEntityContribution:
    """Create or refresh a source-level entity contribution."""

    envelope = require_projection_envelope(projection_envelope)
    if envelope.project_id != project_id:
        raise ProjectionContractError(
            "projection envelope project_id does not match entity contribution project_id"
        )
    if envelope.tenant_id != tenant_id:
        raise ProjectionContractError(
            "projection envelope tenant_id does not match entity contribution tenant_id"
        )
    contribution_key = _nonempty(contribution_key, "contribution_key", max_length=512)
    extractor_id = _nonempty(extractor_id, "extractor_id", max_length=160)
    entity_type = _nonempty(entity_type, "entity_type", max_length=MAX_ENTITY_TYPE_LENGTH).lower()
    entity_name = _nonempty(entity_name, "entity_name", max_length=MAX_ENTITY_NAME_LENGTH)
    evidence = _trim(evidence_text, max_length=4000)
    normalized_evidence_locator = validate_asset_locator(
        envelope.source.asset_kind,
        evidence_locator,
        role="entity contribution evidence_locator",
    )

    stmt = (
        select(OntologyEntityContribution)
        .where(col(OntologyEntityContribution.project_id) == project_id)
        .where(
            col(OntologyEntityContribution.source_asset_kind) == envelope.source.asset_kind.value
        )
        .where(col(OntologyEntityContribution.source_asset_id) == envelope.source.asset_id)
        .where(col(OntologyEntityContribution.write_scope) == envelope.write_scope)
        .where(col(OntologyEntityContribution.contribution_key) == contribution_key)
    )
    if tenant_id is None:
        stmt = stmt.where(col(OntologyEntityContribution.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(OntologyEntityContribution.tenant_id) == tenant_id)
    row = session.scalars(stmt).one_or_none()
    # A property with a blank name is not a property: it cannot carry
    # provenance (the output locator requires a non-empty property name) and
    # would fail the whole contribution at projection time. Machine-extracted
    # records occasionally emit an empty attribute key, so drop those here at
    # the contribution boundary rather than let one poison the document.
    next_properties = {
        key: value for key, value in (entity_properties or {}).items() if str(key).strip()
    }
    projection_values = generated_entity_projection_column_values(
        envelope,
        properties=_entity_output_properties(next_properties),
    )
    projection_values["source_locator"] = normalized_evidence_locator
    if row is None:
        row = OntologyEntityContribution(
            tenant_id=tenant_id,
            project_id=project_id,
            contribution_key=contribution_key,
            extractor_id=extractor_id,
            entity_type=entity_type,
            entity_name=entity_name,
            entity_properties=next_properties,
            evidence_text=evidence,
            evidence_locator=normalized_evidence_locator,
            status=CONTRIBUTION_STATUS_EXTRACTED,
            **projection_values,
        )
    else:
        changed = (
            row.entity_type != entity_type
            or row.entity_name != entity_name
            or dict(row.entity_properties or {}) != next_properties
            or row.evidence_text != evidence
            or row.evidence_locator != normalized_evidence_locator
        )
        row.extractor_id = extractor_id
        row.entity_type = entity_type
        row.entity_name = entity_name
        row.entity_properties = next_properties
        row.evidence_text = evidence
        row.evidence_locator = normalized_evidence_locator
        if changed or row.canonical_entity_id is None:
            row.status = CONTRIBUTION_STATUS_EXTRACTED
        for key, value in projection_values.items():
            setattr(row, key, value)
    session.add(row)
    session.flush()
    return row
