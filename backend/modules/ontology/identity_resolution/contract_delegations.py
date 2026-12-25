"""Stamp signed model-use authority onto every new resolution contract version."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from fastapi import HTTPException
from sqlmodel import Session

from backend.core.middleware.principal_context import get_access_principal, in_http_request
from backend.models.knowledge.identity_resolution import EntityResolutionContract
from backend.modules.ontology.identity_resolution.contract_policy_columns import (
    CONTRACT_MODEL_DELEGATION_KEY,
    CONTRACT_SCORER_DELEGATION_KEY,
)
from backend.modules.ontology.identity_resolution.model_delegation import (
    MODEL_DELEGATION_PURPOSE,
    admit_model_delegation,
    native_model_actor,
    read_contract_model_delegation,
    reseal_for_successor,
)
from backend.modules.ontology.identity_resolution.scorer_delegation import (
    SCORER_DELEGATION_PURPOSE,
    admit_scorer_delegation,
    read_contract_scorer_delegation,
    scorer_pin,
)
from backend.modules.permissions.disclosure import is_public_disclosure


def stamp_contract_model_delegation(
    session: Session,
    contract: EntityResolutionContract,
    *,
    current: EntityResolutionContract | None,
    preserve: bool = False,
    authority_sources: Sequence[EntityResolutionContract] | None = None,
) -> None:
    """Ignore caller receipts; mint from a native person or keep unchanged stored authority.

    A contract that runs the M2 encoder, the configured M3 scorer, or both gets
    one receipt per model. A native person (or their admitted agent root) mints
    fresh receipts; a reviewed system re-save may only reseal the stored ones
    when the caller asked to preserve them and the model pins are unchanged.
    The stored authority is read from ``authority_sources`` in order, ``current``
    when none are given. Any other writer is refused rather than saving a model
    it cannot authorize.
    """
    from backend.workers.access_context import system_access_active

    metadata = dict(contract.metadata_json or {})
    metadata.pop(CONTRACT_MODEL_DELEGATION_KEY, None)
    metadata.pop(CONTRACT_SCORER_DELEGATION_KEY, None)
    contract.metadata_json = metadata
    config = contract.splink_blocking_config or {}
    uses_encoder = config.get("embedding_provider") == "lodge_model_asset"
    uses_scorer = metadata.get("resolution_scoring_method") == "configured_model"
    if contract.project_id is None or not (uses_encoder or uses_scorer):
        return
    native = native_model_actor(session, contract.project_id) is not None
    if not native and (
        in_http_request()
        or is_public_disclosure()
        or get_access_principal() is not None
        or not system_access_active()
    ):
        raise HTTPException(403, "A signed-in person must authorize automatic model use")
    sources = list(authority_sources) if authority_sources is not None else [current]
    sources = [row for row in sources if row is not None] if preserve else []
    receipts: dict[str, dict[str, Any] | None] = {}
    if uses_encoder:
        if native:
            receipts[CONTRACT_MODEL_DELEGATION_KEY] = admit_model_delegation(
                session,
                project_id=contract.project_id,
                tenant_id=contract.tenant_id,
                project_branch_id=contract.project_branch_id,
                blocking_config=config,
                contract_id=contract.id,
                contract_version=contract.version,
            )
        else:
            receipts[CONTRACT_MODEL_DELEGATION_KEY] = _carried(
                sources,
                contract,
                read=read_contract_model_delegation,
                pins_match=lambda source: source.splink_blocking_config == config,
                purpose=MODEL_DELEGATION_PURPOSE,
            )
    if uses_scorer:
        if native:
            receipts[CONTRACT_SCORER_DELEGATION_KEY] = admit_scorer_delegation(
                session,
                project_id=contract.project_id,
                tenant_id=contract.tenant_id,
                project_branch_id=contract.project_branch_id,
                metadata=metadata,
                contract_id=contract.id,
                contract_version=contract.version,
            )
        else:
            receipts[CONTRACT_SCORER_DELEGATION_KEY] = _carried(
                sources,
                contract,
                read=read_contract_scorer_delegation,
                pins_match=lambda source: (
                    scorer_pin(source.metadata_json or {}) == scorer_pin(metadata)
                ),
                purpose=SCORER_DELEGATION_PURPOSE,
            )
    contract.metadata_json = {
        **metadata,
        **{key: receipt for key, receipt in receipts.items() if receipt is not None},
    }


def _carried(
    sources: Sequence[EntityResolutionContract],
    contract: EntityResolutionContract,
    *,
    read: Callable[[EntityResolutionContract], dict[str, Any] | None],
    pins_match: Callable[[EntityResolutionContract], bool],
    purpose: bytes,
) -> dict[str, Any] | None:
    """The first source's stored authority resealed for ``contract``, or None.

    A source whose model pins differ from the successor's never covers it, so
    its receipt is not even read.
    """
    for source in sources:
        if not pins_match(source):
            continue
        receipt = reseal_for_successor(
            read(source), contract, current=source, pins_unchanged=True, purpose=purpose
        )
        if receipt is not None:
            return receipt
    return None
