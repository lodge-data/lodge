"""Signed native delegation for automatic configured-M3 scoring.

A resolution worker has no signed-in person, and Model Workspace inference
must always be requested by one. The person who saves a contract that pins a
configured M3 model authorizes its automatic use for that exact contract
version and those exact pins; the worker then requests inference as that
person, whose live status and model access are checked again for every batch.
The receipt shares the M2 envelope (``model_delegation.receipt_pin``) under its
own key, schema, intent and signing purpose.
"""

from __future__ import annotations

import copy
import uuid
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import Any

from fastapi import HTTPException
from sqlmodel import Session

from backend.core.auth.api_key_origin import current_api_key_origin
from backend.core.middleware.principal_context import get_access_principal
from backend.models.knowledge.identity_resolution import EntityResolutionContract
from backend.models.modeling.serving import ModelDeployment
from backend.modules.modeling.serving_intents import require_serving_intent
from backend.modules.ontology.identity_resolution.contract_policy_columns import (
    CONTRACT_SCORER_DELEGATION_KEY,
)
from backend.modules.ontology.identity_resolution.model_delegation import (
    delegator_lapse,
    delegator_reader,
    receipt_pin,
    seal_receipt,
)
from backend.modules.ontology.identity_resolution.scoring_models import (
    RESOLUTION_MODEL_ID_KEYS,
    validate_resolution_model_selection,
)
from backend.modules.ontology.identity_resolution.types_constants import (
    AdjudicatorFailedError,
)
from backend.modules.permissions.data_access.record_admission import assert_governed
from backend.modules.permissions.disclosure import is_public_disclosure

SCORER_DELEGATION_SCHEMA = "lodge.m3.requester.v1"
SCORER_DELEGATION_INTENT = "entity_resolution_scoring"
SCORER_DELEGATION_PURPOSE = b"lodge:m3-model-delegation:v1"
SCORER_AUTHORIZATION_REQUIRED = (
    "Configured M3 scoring is not authorized for this resolution contract version. "
    "A signed-in person who can use the model must save the contract again (or "
    "re-select its model) to authorize automatic M3 use; holding the run without "
    "falling back to another scorer"
)


def scorer_pin(metadata: Mapping[str, Any]) -> dict[str, Any] | None:
    """The exact M3 identity a configured-model contract runs, or None."""
    if metadata.get("resolution_scoring_method") != "configured_model":
        return None
    try:
        pin: dict[str, Any] = {
            name: str(uuid.UUID(str(metadata[key])))
            for name, key in RESOLUTION_MODEL_ID_KEYS.items()
        }
        served_model_id = str(metadata["learned_scorer_served_model_id"]).strip()
        render_version = int(metadata["learned_scorer_render_version"])
    except (KeyError, TypeError, ValueError):
        return None
    if not served_model_id or render_version < 1:
        return None
    return {**pin, "served_model_id": served_model_id, "render_version": render_version}


def validate_scorer_delegation(
    value: Any,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    project_branch_id: uuid.UUID | None,
    metadata: Mapping[str, Any],
    contract_id: uuid.UUID,
    contract_version: int,
) -> dict[str, Any] | None:
    """A copy of the receipt when it signs exactly this contract's M3 pins."""
    expected = scorer_pin(metadata)
    selected = receipt_pin(
        value,
        schema=SCORER_DELEGATION_SCHEMA,
        intent=SCORER_DELEGATION_INTENT,
        purpose=SCORER_DELEGATION_PURPOSE,
        project_id=project_id,
        tenant_id=tenant_id,
        project_branch_id=project_branch_id,
        contract_id=contract_id,
        contract_version=contract_version,
    )
    if expected is None or selected != expected:
        return None
    return copy.deepcopy(value)


def read_contract_scorer_delegation(contract: EntityResolutionContract) -> dict[str, Any] | None:
    if contract.project_id is None:
        return None
    metadata = contract.metadata_json or {}
    return validate_scorer_delegation(
        metadata.get(CONTRACT_SCORER_DELEGATION_KEY),
        project_id=contract.project_id,
        tenant_id=contract.tenant_id,
        project_branch_id=contract.project_branch_id,
        metadata=metadata,
        contract_id=contract.id,
        contract_version=contract.version,
    )


def admit_scorer_delegation(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    project_branch_id: uuid.UUID | None,
    metadata: Mapping[str, Any],
    contract_id: uuid.UUID,
    contract_version: int,
) -> dict[str, Any]:
    """Mint M3 intent only from native HTTP or an admitted agent root that may use it."""
    pin = scorer_pin(metadata)
    if pin is None:
        raise HTTPException(409, "The saved resolution model selection is invalid")
    with delegator_reader(session, project_id=project_id, tenant_id=tenant_id) as (
        reader,
        delegator,
    ):
        try:
            validate_resolution_model_selection(
                reader, project_id=project_id, metadata=dict(metadata)
            )
        except ValueError as exc:
            raise HTTPException(409, f"The saved resolution model is unavailable: {exc}") from exc
        deployment = reader.get(ModelDeployment, uuid.UUID(pin["deployment_id"]))
        assert deployment is not None  # The governed selection validated it.
        require_serving_intent(reader, deployment, capability="model.infer")
        return seal_receipt(
            schema=SCORER_DELEGATION_SCHEMA,
            intent=SCORER_DELEGATION_INTENT,
            purpose=SCORER_DELEGATION_PURPOSE,
            actor_id=delegator,
            project_id=project_id,
            tenant_id=tenant_id,
            project_branch_id=project_branch_id,
            pin=pin,
            contract_id=contract_id,
            contract_version=contract_version,
        )


def scorer_requester(contract: EntityResolutionContract) -> uuid.UUID:
    """The person automatic M3 inference runs as; holds the run when there is none.

    A reviewed worker (no principal) runs as the contract's delegator. A
    current person may score only when they are that delegator; nobody else,
    no API-key caller and no public app can borrow the stored authority.
    """
    from backend.workers.access_context import system_access_active

    authority = read_contract_scorer_delegation(contract)
    if authority is None:
        raise AdjudicatorFailedError(SCORER_AUTHORIZATION_REQUIRED)
    requester = uuid.UUID(authority["actor_id"])
    principal = get_access_principal()
    if is_public_disclosure():
        raise AdjudicatorFailedError(
            "Configured M3 scoring is unavailable through a public app; holding the run"
        )
    if principal is None:
        if not system_access_active():
            raise AdjudicatorFailedError(
                "Configured M3 scoring runs only in a reviewed resolution worker; holding the run"
            )
    elif (
        principal.kind != "user"
        or principal.principal_id != str(requester)
        or current_api_key_origin()
    ):
        raise AdjudicatorFailedError(
            "Configured M3 scoring must run as the person who authorized this contract's "
            "model; holding the run"
        )
    return requester


@contextmanager
def delegated_scorer_session(requester: uuid.UUID, *, project_id: uuid.UUID) -> Iterator[Session]:
    """A governed work session, after re-checking the delegator is still active.

    The caller enters the delegator's principal scope first, so this session
    and the inference executed after it closes both run as that person.
    """
    from backend.core.db import session as db_sessions

    with db_sessions.get_session() as reader:
        assert_governed(reader)
        lapse = delegator_lapse(reader, project_id, requester)
        if lapse == "inactive":
            raise AdjudicatorFailedError(
                "The person who authorized this contract's configured M3 model is no longer "
                "active in this organization. A signed-in person must save the contract again "
                "to authorize automatic M3 use; holding the run"
            )
        if lapse == "password_change":
            raise AdjudicatorFailedError(
                "The person who authorized this contract's configured M3 model must sign in "
                "and change their password before automatic M3 use resumes; holding the run"
            )
        yield reader


__all__ = [
    "SCORER_AUTHORIZATION_REQUIRED",
    "SCORER_DELEGATION_PURPOSE",
    "admit_scorer_delegation",
    "delegated_scorer_session",
    "read_contract_scorer_delegation",
    "scorer_pin",
    "scorer_requester",
    "validate_scorer_delegation",
]
