"""Entity-projection findings for ontology E2E audits."""

from __future__ import annotations

from typing import Any


def add_entity_projection_findings(
    findings: list[dict[str, Any]],
    entity_projection: dict[str, Any],
) -> None:
    lineage = entity_projection.get("tabular_entity_lineage") or {}
    missing = int(lineage.get("entities_missing_source_lineage") or 0)
    if missing:
        findings.append(
            {
                "severity": "error",
                "code": "tabular_entities_missing_source_lineage",
                "message": (
                    "Active tabular entities are missing datatable source lineage edges."
                ),
                "missing_entities": missing,
                "active_tabular_entities": int(lineage.get("active_tabular_entities") or 0),
            }
        )
    archived_claims = entity_projection.get("archived_entity_identifier_claims") or {}
    revision_uncovered_claims = int(archived_claims.get("revision_uncovered_claims") or 0)
    if revision_uncovered_claims:
        findings.append(
            {
                "severity": "warning",
                "code": "archived_entity_identifier_claims_uncovered",
                "message": (
                    "Unrevoked identifier claims remain attached to archived entities "
                    "outside the active graph revision chain. They are excluded from "
                    "active read-model claim coverage and should be revoked or covered "
                    "by revision membership."
                ),
                "count": revision_uncovered_claims,
                "summary": archived_claims,
                "details": (
                    entity_projection.get("archived_entity_identifier_claims_top") or []
                )[:10],
            }
        )
    unbound_claims = entity_projection.get("unbound_identifier_claims_top") or []
    if unbound_claims:
        findings.append(
            {
                "severity": "error",
                "code": "unbound_identifier_claims",
                "message": (
                    "Unrevoked identifier claims are not bound to live or archived entity "
                    "rows. Resolution evidence must stay attached to an entity or be "
                    "revoked."
                ),
                "details": unbound_claims[:10],
            }
        )
    locator_health = entity_projection.get("missing_identifier_claim_source_locators") or {}
    missing_locators = int(locator_health.get("missing_source_locator_claims") or 0)
    if missing_locators:
        findings.append(
            {
                "severity": "warning",
                "code": "identifier_claim_source_locators_missing",
                "message": (
                    "Active identifier claims are missing source locators. Resolution "
                    "can still use the identifier value, but claim-level evidence should "
                    "be repaired from source lineage or regenerated from source-defined "
                    "projection contracts."
                ),
                "count": missing_locators,
                "summary": locator_health,
                "details": (
                    entity_projection.get("missing_identifier_claim_source_locators_top")
                    or []
                )[:10],
            }
        )
