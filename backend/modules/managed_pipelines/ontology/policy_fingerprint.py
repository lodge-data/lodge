"""Fingerprint of the ontology policy a pipeline step froze for its table."""

from __future__ import annotations

import hashlib
import json
import uuid
from typing import Any

from sqlmodel import Session

from backend.models.pipelines import ManagedPipelineRun


def policy_fingerprint(policy: Any, contract: Any) -> str:
    payload = {
        "policy_id": policy.policy_id,
        "mode": policy.mode,
        "stage_order": policy.stage_order,
        "checkpoint_asset_keys": policy.checkpoint_asset_keys,
        "metadata": policy.policy_row.metadata_json if policy.policy_row is not None else {},
        "contract": contract.to_dict(),
    }
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def current_table_policy_fingerprint(
    session: Session, run: ManagedPipelineRun, table_id: uuid.UUID
) -> str:
    from backend.modules.assets import AssetKind
    from backend.modules.ontology.asset_contracts.service import compile_ontology_contract
    from backend.modules.ontology.projection.policy_runner import resolve_projection_policy

    policy = resolve_projection_policy(
        session,
        tenant_id=run.tenant_id,
        project_id=run.project_id,
        source_asset_kind=AssetKind.DATATABLE,
        source_asset_id=table_id,
        target_asset_key="tabular_ontology",
    )
    contract = compile_ontology_contract(
        session,
        project_id=run.project_id,
        source_asset_kind=AssetKind.DATATABLE,
        source_asset_id=table_id,
        target_asset_key="tabular_ontology",
        resolved_policy=policy,
    )
    return policy_fingerprint(policy, contract)
