"""Response payload helpers for document authority claim backfills."""

from __future__ import annotations

import uuid
from typing import Any


def skipped_payload(entity_type_name: str, reason: str) -> dict[str, Any]:
    return {
        "status": "skipped",
        "reason": reason,
        "entity_type": entity_type_name,
        "dry_run": False,
        "entity_unique_namespaces": [],
        "total_proposals": 0,
        "affected_claims": 0,
        "samples": [],
    }


def result_payload(
    *,
    entity_type_name: str,
    contract_id: uuid.UUID,
    contract_version: int,
    namespaces: list[str],
    dry_run: bool,
    total_proposals: int,
    affected_claims: int,
    samples: list[dict[str, Any]],
) -> dict[str, Any]:
    return {
        "status": "dry_run" if dry_run else "completed",
        "entity_type": entity_type_name,
        "contract_id": str(contract_id),
        "contract_version": contract_version,
        "dry_run": dry_run,
        "entity_unique_namespaces": namespaces,
        "total_proposals": total_proposals,
        "affected_claims": affected_claims,
        "truncated": total_proposals > affected_claims,
        "samples": samples,
    }


def proposal_sample(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "target_entity_id": str(row["target_entity_id"]),
        "target_canonical_name": row["target_canonical_name"],
        "authority_entity_id": str(row["authority_entity_id"]),
        "authority_canonical_name": row["authority_canonical_name"],
        "authority_claim_id": str(row["authority_claim_id"]),
        "namespace": row["namespace_name"],
        "normalized_value": row["normalized_value"],
    }
