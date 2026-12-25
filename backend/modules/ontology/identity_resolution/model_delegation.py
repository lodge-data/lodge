"""Server-owned, scoped native delegation for automatic contract model use.

One signed receipt envelope serves every model a resolution contract runs
automatically: the M2 encoder here, and the configured M3 scorer in
``scorer_delegation``. Each kind has its own metadata key, schema, intent and
signing purpose, so a receipt for one model can never authorize the other.
"""

from __future__ import annotations

import copy
import hmac
import json
import re
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

from fastapi import HTTPException
from sqlmodel import Session

from backend.config import settings
from backend.core.auth.api_key_origin import current_api_key_origin
from backend.core.auth.request_identity import verified_http_caller
from backend.core.authz.memo import authz_memo_scope
from backend.core.middleware.principal_context import get_access_principal, in_http_request
from backend.models.access.users import User
from backend.models.knowledge.identity_resolution import EntityResolutionContract
from backend.models.modeling.serving import ModelDeployment
from backend.models.projects.projects import Project
from backend.modules.modeling.serving_intents import require_serving_intent
from backend.modules.ontology.identity_resolution.contract_policy_columns import (
    CONTRACT_MODEL_DELEGATION_KEY,
)
from backend.modules.ontology.identity_resolution.entity_encoder_models import (
    ReadyEntityEncoder,
    ready_entity_encoder_for_deployment,
)
from backend.modules.permissions.data_access.grant_inputs import persisted_actor
from backend.modules.permissions.disclosure import is_public_disclosure

MODEL_DELEGATION_SCHEMA = "lodge.m2.requester.v1"
MODEL_DELEGATION_INTENT = "ontology_entity_embeddings"
_SHA256 = re.compile(r"[0-9a-f]{64}\Z")
MODEL_DELEGATION_PURPOSE = b"lodge:m2-model-delegation:v1"
_AGENT_PURPOSE = b"lodge:m2-native-agent-admission:v1"
NativeAdmission = Callable[[Session, uuid.UUID], uuid.UUID | None]
_native_agent_admission: ContextVar[tuple[NativeAdmission | None] | None] = ContextVar(
    "native_agent_model_admission", default=None
)
_RECEIPT_FIELDS = frozenset(
    {
        "schema",
        "kind",
        "actor_id",
        "project_id",
        "tenant_id",
        "project_branch_id",
        "intent",
        "pins",
        "contract_id",
        "contract_version",
        "previous_contract_id",
        "previous_contract_version",
        "signature",
    }
)


def _signature(payload: dict[str, Any], purpose: bytes) -> str:
    secret = settings.effective_auth_signing_key.encode()
    if len(secret) < 32:
        raise ValueError("Model delegation requires a configured authentication signing key")
    key = hmac.digest(secret, purpose, "sha256")
    encoded = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode()
    return hmac.digest(key, encoded, "sha256").hex()


def _sealed(payload: dict[str, Any], purpose: bytes) -> dict[str, Any]:
    unsigned = {key: value for key, value in payload.items() if key != "signature"}
    return {**unsigned, "signature": _signature(unsigned, purpose)}


def _verified(value: Any, purpose: bytes) -> bool:
    if (
        not isinstance(value, dict)
        or not isinstance(value.get("signature"), str)
        or not _SHA256.fullmatch(value["signature"])
    ):
        return False
    try:
        expected = _signature(
            {key: item for key, item in value.items() if key != "signature"}, purpose
        )
    except (TypeError, ValueError):
        return False
    return hmac.compare_digest(value["signature"], expected)


def seal_native_agent_admission(payload: dict[str, Any]) -> dict[str, Any]:
    """Seal only the native HTTP proof assembled by the agent admission boundary."""
    return _sealed(payload, _AGENT_PURPOSE)


def verify_native_agent_admission(value: Any) -> bool:
    return _verified(value, _AGENT_PURPOSE)


@contextmanager
def native_model_admission_scope(admission: NativeAdmission | None) -> Iterator[None]:
    """Carry an explicitly validated agent admission, never a restored person flag."""
    token = _native_agent_admission.set((admission,))
    try:
        yield
    finally:
        _native_agent_admission.reset(token)


def native_model_actor(session: Session, project_id: uuid.UUID) -> uuid.UUID | None:
    if current_api_key_origin() or is_public_disclosure():
        return None
    agent_scope = _native_agent_admission.get()
    if agent_scope is not None:
        admission = agent_scope[0]
        return admission(session, project_id) if admission is not None else None
    principal = get_access_principal()
    caller = verified_http_caller()
    if (
        in_http_request()
        and principal is not None
        and principal.kind == "user"
        and caller is not None
        and caller.user_id == principal.principal_id
        and caller.principal_kind == "user"
        and not caller.public_app_viewer
        and caller.api_key_id is None
        and caller.granted_scopes is None
        and caller.granted_project_ids is None
        and not caller.delegated_project_authority
        and not caller.force_password_change
    ):
        try:
            return uuid.UUID(principal.principal_id)
        except ValueError:
            return None
    return None


def current_native_model_actor(session: Session, project_id: uuid.UUID) -> uuid.UUID | None:
    """Read the explicit native root; a restored user is never an admission."""
    from backend.modules.managed_pipelines.actor_access import actor_reader

    actor_id = native_model_actor(session, project_id)
    if actor_id is None:
        return None
    project = session.get(Project, project_id)
    if project is None:
        return None
    try:
        with (
            authz_memo_scope(enabled=False),
            actor_reader(session, project, actor_id, fresh=True) as reader,
        ):
            persisted_actor(reader, project_id, actor_id)
            person = reader.get(User, actor_id)
            if person is None or person.force_password_change:
                return None
    except PermissionError:
        return None
    return actor_id


def encoder_pin(encoder: ReadyEntityEncoder) -> dict[str, str]:
    return {
        "deployment_id": str(encoder.deployment_id),
        "model_id": str(encoder.model_id),
        "model_version_id": str(encoder.model_version_id),
        "embedding_version": encoder.embedding_version,
        "artifact_sha256": encoder.artifact_sha256,
    }


def receipt_pin(
    value: Any,
    *,
    schema: str,
    intent: str,
    purpose: bytes,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    project_branch_id: uuid.UUID | None,
    contract_id: uuid.UUID,
    contract_version: int,
) -> dict[str, Any] | None:
    """The one pin of a signed receipt for this exact contract, or None.

    Every delegation kind passes through here: exact fields, native person,
    intent, contract id and version, project, tenant, Main-or-same branch, and
    a signature under the kind's own purpose. Kind-specific pin checks follow.
    """
    if (
        not isinstance(value, dict)
        or set(value) != _RECEIPT_FIELDS
        or value.get("schema") != schema
        or value.get("kind") != "native_user"
        or value.get("intent") != intent
        or value.get("contract_id") != str(contract_id)
        or value.get("contract_version") != contract_version
        or value.get("project_id") != str(project_id)
        or value.get("tenant_id") != (str(tenant_id) if tenant_id else None)
        or value.get("project_branch_id")
        not in (None, str(project_branch_id) if project_branch_id else None)
    ):
        return None
    try:
        uuid.UUID(str(value["actor_id"]))
    except (TypeError, ValueError):
        return None
    pins = value.get("pins")
    if not isinstance(pins, list) or len(pins) != 1 or not isinstance(pins[0], dict):
        return None
    if not _verified(value, purpose):
        return None
    return pins[0]


def validate_model_delegation(
    value: Any,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    project_branch_id: uuid.UUID | None,
    blocking_config: dict[str, Any],
    contract_id: uuid.UUID,
    contract_version: int,
    encoder: ReadyEntityEncoder | None = None,
) -> dict[str, Any] | None:
    """Validate stored authority and exact pins; Main intent inherits normally."""
    if blocking_config.get("embedding_provider") != "lodge_model_asset" or blocking_config.get(
        "embedding_project_id"
    ) != str(project_id):
        return None
    try:
        deployment_id = str(uuid.UUID(str(blocking_config["embedding_deployment_id"])))
    except (KeyError, TypeError, ValueError):
        return None
    selected = receipt_pin(
        value,
        schema=MODEL_DELEGATION_SCHEMA,
        intent=MODEL_DELEGATION_INTENT,
        purpose=MODEL_DELEGATION_PURPOSE,
        project_id=project_id,
        tenant_id=tenant_id,
        project_branch_id=project_branch_id,
        contract_id=contract_id,
        contract_version=contract_version,
    )
    if selected is None or set(selected) != {
        "deployment_id",
        "model_id",
        "model_version_id",
        "embedding_version",
        "artifact_sha256",
    }:
        return None
    try:
        identifiers = [
            str(uuid.UUID(str(selected[key])))
            for key in ("deployment_id", "model_id", "model_version_id")
        ]
        digest = selected["artifact_sha256"]
        if (
            not isinstance(digest, str)
            or not _SHA256.fullmatch(digest)
            or selected["embedding_version"] != f"model-asset-{identifiers[2]}-{digest[:12]}"
            or identifiers[0] != deployment_id
            or selected["embedding_version"] != blocking_config.get("embedding_model_version")
        ):
            return None
    except (KeyError, TypeError, ValueError):
        return None
    for key, field in (
        ("embedding_model_asset_id", "model_id"),
        ("embedding_model_version_id", "model_version_id"),
        ("embedding_artifact_sha256", "artifact_sha256"),
    ):
        if key in blocking_config and blocking_config[key] != selected[field]:
            return None
    if encoder is not None and selected != encoder_pin(encoder):
        return None
    return copy.deepcopy(value)


def read_contract_model_delegation(contract: EntityResolutionContract) -> dict[str, Any] | None:
    if contract.project_id is None:
        return None
    return validate_model_delegation(
        (contract.metadata_json or {}).get(CONTRACT_MODEL_DELEGATION_KEY),
        project_id=contract.project_id,
        tenant_id=contract.tenant_id,
        project_branch_id=contract.project_branch_id,
        blocking_config=contract.splink_blocking_config or {},
        contract_id=contract.id,
        contract_version=contract.version,
    )


def delegator_lapse(reader: Session, project_id: uuid.UUID, actor_id: uuid.UUID) -> str | None:
    """Why a delegating person can no longer act now, read live and unmemoized."""
    with authz_memo_scope(enabled=False):
        try:
            persisted_actor(reader, project_id, actor_id)
        except PermissionError:
            return "inactive"
        person = reader.get(User, actor_id)
        if person is None or person.force_password_change:
            return "password_change"
    return None


@contextmanager
def delegator_reader(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    actor_id: uuid.UUID | None = None,
) -> Iterator[tuple[Session, uuid.UUID]]:
    """The admitted native person's fresh governed reader, after live status checks."""
    from backend.modules.managed_pipelines.actor_access import actor_reader

    delegator = native_model_actor(session, project_id)
    if delegator is None or (actor_id is not None and actor_id != delegator):
        raise HTTPException(403, "A signed-in person must authorize automatic model use")
    project = session.get(Project, project_id)
    if project is None or project.tenant_id != tenant_id:
        raise HTTPException(403, "The model delegation project is unavailable")
    with (
        authz_memo_scope(enabled=False),
        actor_reader(session, project, delegator, fresh=True) as reader,
    ):
        lapse = delegator_lapse(reader, project.id, delegator)
        if lapse == "inactive":
            raise HTTPException(
                403, "The requesting person is no longer active in this organization"
            )
        if lapse == "password_change":
            raise HTTPException(403, "The requesting person must change their password")
        yield reader, delegator


def seal_receipt(
    *,
    schema: str,
    intent: str,
    purpose: bytes,
    actor_id: uuid.UUID,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    project_branch_id: uuid.UUID | None,
    pin: dict[str, Any],
    contract_id: uuid.UUID,
    contract_version: int,
) -> dict[str, Any]:
    return _sealed(
        {
            "schema": schema,
            "kind": "native_user",
            "actor_id": str(actor_id),
            "project_id": str(project_id),
            "tenant_id": str(tenant_id) if tenant_id else None,
            "project_branch_id": str(project_branch_id) if project_branch_id else None,
            "intent": intent,
            "pins": [pin],
            "contract_id": str(contract_id),
            "contract_version": contract_version,
            "previous_contract_id": None,
            "previous_contract_version": None,
        },
        purpose,
    )


def admit_model_delegation(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    project_branch_id: uuid.UUID | None,
    blocking_config: dict[str, Any],
    contract_id: uuid.UUID,
    contract_version: int,
    actor_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    """Mint exact model intent only from real native HTTP or an admitted agent root."""
    with delegator_reader(
        session, project_id=project_id, tenant_id=tenant_id, actor_id=actor_id
    ) as (reader, delegator):
        try:
            deployment_id = uuid.UUID(str(blocking_config["embedding_deployment_id"]))
        except (KeyError, TypeError, ValueError):
            raise HTTPException(409, "The saved encoder deployment is invalid") from None
        encoder = ready_entity_encoder_for_deployment(
            reader, project_id=project_id, deployment_id=deployment_id
        )
        if encoder is None:
            raise HTTPException(409, "The saved encoder is no longer eligible")
        deployment = reader.get(ModelDeployment, deployment_id)
        if deployment is None:
            raise HTTPException(409, "The saved encoder is unavailable")
        require_serving_intent(reader, deployment, capability="model.infer")
        receipt = seal_receipt(
            schema=MODEL_DELEGATION_SCHEMA,
            intent=MODEL_DELEGATION_INTENT,
            purpose=MODEL_DELEGATION_PURPOSE,
            actor_id=delegator,
            project_id=project_id,
            tenant_id=tenant_id,
            project_branch_id=project_branch_id,
            pin=encoder_pin(encoder),
            contract_id=contract_id,
            contract_version=contract_version,
        )
        if (
            validate_model_delegation(
                receipt,
                project_id=project_id,
                tenant_id=tenant_id,
                project_branch_id=project_branch_id,
                blocking_config=blocking_config,
                contract_id=contract_id,
                contract_version=contract_version,
                encoder=encoder,
            )
            is None
        ):
            raise HTTPException(409, "The encoder delegation does not match its saved identity")
        return receipt


def reseal_for_successor(
    receipt: dict[str, Any] | None,
    contract: EntityResolutionContract,
    *,
    current: EntityResolutionContract,
    pins_unchanged: bool,
    purpose: bytes,
) -> dict[str, Any] | None:
    """Carry the stored person's authority onto an unchanged successor version.

    ``current`` is the version the receipt was signed for. A receipt scoped to
    ``current``'s branch also covers a Main successor of that branch-scoped
    version: the person authorized these exact pins for this policy, which is
    now Main's. The resealed receipt names the successor's own branch scope.
    """
    successor_branch = str(contract.project_branch_id) if contract.project_branch_id else None
    source_branch = str(current.project_branch_id) if current.project_branch_id else None
    if (
        receipt is None
        or not pins_unchanged
        or current.entity_type_name != contract.entity_type_name
        or current.project_id != contract.project_id
        or current.tenant_id != contract.tenant_id
        or receipt["project_branch_id"]
        not in (None, successor_branch, source_branch if successor_branch is None else None)
    ):
        return None
    return _sealed(
        {
            **receipt,
            # A Main-wide receipt stays Main-wide; a branch one now names the successor's scope.
            "project_branch_id": None if receipt["project_branch_id"] is None else successor_branch,
            "contract_id": str(contract.id),
            "contract_version": contract.version,
            "previous_contract_id": str(current.id),
            "previous_contract_version": current.version,
        },
        purpose,
    )
