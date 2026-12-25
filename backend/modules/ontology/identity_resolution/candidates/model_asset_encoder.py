"""Current requester authority for pinned M2 inference and cached resolution inputs."""

from __future__ import annotations

import copy
import hashlib
import json
import uuid
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import Any

from fastapi import HTTPException
from sqlmodel import Session

from backend.core.auth.api_key_origin import current_api_key_origin
from backend.core.authz.memo import authz_memo_scope
from backend.core.middleware.principal_context import get_access_principal
from backend.core.middleware.tenant_context import get_tenant_id
from backend.models.knowledge.entity_embeddings import EMBEDDING_DIMENSION
from backend.models.modeling.serving import ModelDeployment
from backend.models.projects.projects import Project
from backend.modules.modeling.serving_intents import require_serving_intent
from backend.modules.ontology.identity_resolution.entity_encoder_models import (
    ReadyEntityEncoder,
    ready_entity_encoder_for_deployment,
)
from backend.modules.permissions.data_access.grant_inputs import persisted_actor
from backend.modules.permissions.disclosure import is_public_disclosure

MODEL_REQUESTER_KEY = "model_requester_authority"


def uses_model_asset(config: Mapping[str, Any]) -> bool:
    return str(config.get("embedding_provider") or "").strip() == "lodge_model_asset" or str(
        config.get("embedding_model_version") or ""
    ).startswith("model-asset-")


def require_run_model_authority(session: Session, run) -> None:
    """A retry cannot restore an old contract's grant after successor admission failed."""
    from backend.models.knowledge.identity_resolution import EntityResolutionContract
    from backend.modules.ontology.identity_resolution.model_delegation import (
        current_native_model_actor,
        validate_model_delegation,
    )

    contract = session.get(EntityResolutionContract, run.contract_id)
    if contract is None:
        raise HTTPException(409, "This resolution setup is unavailable")
    if not uses_model_asset(contract.splink_blocking_config or {}):
        return
    if current_native_model_actor(session, run.project_id) is None:
        raise HTTPException(403, "A signed-in person must retry a model embedding job")
    authority = validate_model_delegation(
        (run.metadata_json or {}).get(MODEL_REQUESTER_KEY),
        project_id=run.project_id,
        tenant_id=run.tenant_id,
        project_branch_id=run.project_branch_id,
        blocking_config=contract.splink_blocking_config or {},
        contract_id=run.contract_id,
        contract_version=run.contract_version,
    )
    if authority is None:
        raise HTTPException(
            409, "Authorize this resolution setup in a signed-in session, then start a new run"
        )


def contract_requester_authority(
    session: Session,
    contract,
    *,
    actor_id: uuid.UUID | None,
    automatic: bool = False,
) -> dict:
    """Automatic work uses an admitted contract delegation, never its source writer."""
    from backend.core.ontology.branch_scope import current_project_branch_id
    from backend.modules.ontology.identity_resolution.model_delegation import (
        admit_model_delegation,
        read_contract_model_delegation,
    )
    from backend.modules.ontology.identity_resolution.types import InvalidResolutionContractError

    if is_public_disclosure():
        if automatic:
            raise InvalidResolutionContractError("Automatic model use requires a signed-in session")
        raise HTTPException(403, "Model embedding jobs require a signed-in session")
    if automatic:
        from backend.workers.access_context import system_access_active

        if get_access_principal() is not None or not system_access_active():
            raise InvalidResolutionContractError(
                "Automatic encoder use requires its reviewed worker execution."
            )
        authority = read_contract_model_delegation(contract)
        if authority is None:
            raise InvalidResolutionContractError(
                "Authorize this contract's encoder from a signed-in person's session before "
                "running automatic resolution."
            )
        return authority
    if current_api_key_origin():
        raise HTTPException(403, "API-key limits cannot be restored as native encoder authority")
    return admit_model_delegation(
        session,
        project_id=contract.project_id,
        tenant_id=contract.tenant_id,
        project_branch_id=current_project_branch_id(),
        blocking_config=contract.splink_blocking_config or {},
        actor_id=actor_id,
        contract_id=contract.id,
        contract_version=contract.version,
    )


def resolution_requester_authority(
    session: Session,
    *,
    actor_id: uuid.UUID | None,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    cycle_run_id: uuid.UUID | None,
    blocking_config: dict,
    contract_id: uuid.UUID,
    contract_version: int,
) -> dict:
    """Cycle children inherit exact saved scope and pin; workers cannot mint native proof."""
    from backend.core.ontology.branch_scope import current_project_branch_id
    from backend.modules.ontology.identity_resolution.model_delegation import (
        admit_model_delegation,
        validate_model_delegation,
    )

    if cycle_run_id is None:
        return admit_model_delegation(
            session,
            actor_id=actor_id,
            project_id=project_id,
            tenant_id=tenant_id,
            project_branch_id=current_project_branch_id(),
            blocking_config=blocking_config,
            contract_id=contract_id,
            contract_version=contract_version,
        )
    from backend.models.knowledge.identity_resolution import EntityResolutionRun

    root = session.get(EntityResolutionRun, cycle_run_id)
    if (
        root is None
        or root.project_id != project_id
        or root.tenant_id != tenant_id
        or root.created_by != actor_id
    ):
        raise HTTPException(403, "The encoder cycle requester is unavailable")
    authority = validate_model_delegation(
        (root.metadata_json or {}).get(MODEL_REQUESTER_KEY),
        project_id=project_id,
        tenant_id=tenant_id,
        project_branch_id=current_project_branch_id(),
        blocking_config=blocking_config,
        contract_id=contract_id,
        contract_version=contract_version,
    )
    if authority is None:
        raise HTTPException(403, "Reauthorize this encoder job from a signed-in person's session")
    return authority


@contextmanager
def model_asset_reader(
    session: Session,
    config: dict[str, Any],
    *,
    actor_id: uuid.UUID | None = None,
    project_id: uuid.UUID | None = None,
    requester_authority: dict | None = None,
    contract_id: uuid.UUID | None = None,
    contract_version: int | None = None,
) -> Iterator[tuple[Session, ReadyEntityEncoder]]:
    """Restore only the persisted requester around governed model use, never graph reads."""
    with authz_memo_scope(enabled=False):
        from backend.core.ontology.branch_scope import current_project_branch_id
        from backend.modules.managed_pipelines.actor_access import actor_reader
        from backend.modules.ontology.identity_resolution.model_delegation import (
            current_native_model_actor,
            validate_model_delegation,
        )
        from backend.workers.access_context import system_access_active

        principal = get_access_principal()
        if is_public_disclosure():
            raise HTTPException(403, "Model embeddings are unavailable through a public app")
        try:
            configured_project = uuid.UUID(str(config.get("embedding_project_id") or ""))
            deployment_id = uuid.UUID(str(config.get("embedding_deployment_id") or ""))
        except ValueError:
            raise HTTPException(409, "The encoder's saved deployment is invalid") from None
        if project_id is not None and configured_project != project_id:
            raise HTTPException(403, "The encoder belongs to a different project")
        with session.no_autoflush:
            project = session.get(Project, configured_project)
        if project is None or (
            get_tenant_id() is not None and get_tenant_id() != project.tenant_id
        ):
            raise HTTPException(403, "The encoder project is unavailable")
        authority = (
            validate_model_delegation(
                requester_authority,
                project_id=project.id,
                tenant_id=project.tenant_id,
                project_branch_id=current_project_branch_id(),
                blocking_config=config,
                contract_id=contract_id,
                contract_version=contract_version,
            )
            if contract_id is not None and contract_version is not None
            else None
        )
        if requester_authority is not None and authority is None:
            raise HTTPException(403, "The encoder's saved requester authority is unavailable")
        if current_api_key_origin() and not (
            authority is not None and principal is None and system_access_active()
        ):
            raise HTTPException(
                403, "API-key limits cannot be restored as native encoder authority"
            )
        native_actor = (
            current_native_model_actor(session, project.id)
            if principal is not None or authority is None
            else None
        )
        if principal is None:
            if authority is not None and system_access_active():
                actor_id = uuid.UUID(authority["actor_id"])
            elif native_actor is not None:
                actor_id = native_actor
            else:
                raise HTTPException(
                    403, "Reauthorize this encoder job from a signed-in person's session"
                )
        elif principal.kind != "user":
            raise HTTPException(403, "A current person must use the encoder")
        else:
            try:
                current_actor = uuid.UUID(principal.principal_id)
            except ValueError:
                raise HTTPException(403, "The encoder requester is invalid") from None
            saved_actor = (
                uuid.UUID(authority["actor_id"])
                if authority is not None
                else native_actor or actor_id
            )
            if saved_actor is not None and current_actor != saved_actor:
                raise HTTPException(403, "The encoder requester must match the current person")
            if native_actor != current_actor:
                raise HTTPException(403, "The encoder's saved requester authority is unavailable")
            actor_id = current_actor
        with actor_reader(session, project, actor_id, fresh=True) as reader:
            persisted_actor(reader, project.id, actor_id)
            encoder = ready_entity_encoder_for_deployment(
                reader, project_id=project.id, deployment_id=deployment_id
            )
            if encoder is None or encoder.embedding_version != config.get(
                "embedding_model_version"
            ):
                raise HTTPException(409, "The saved encoder is no longer eligible")
            if authority is not None:
                assert contract_id is not None and contract_version is not None
                if (
                    validate_model_delegation(
                        authority,
                        project_id=project.id,
                        tenant_id=project.tenant_id,
                        project_branch_id=current_project_branch_id(),
                        blocking_config=config,
                        encoder=encoder,
                        contract_id=contract_id,
                        contract_version=contract_version,
                    )
                    is None
                ):
                    raise HTTPException(
                        403, "The encoder's saved requester authority is unavailable"
                    )
            for name, expected in (
                ("embedding_model_asset_id", str(encoder.model_id)),
                ("embedding_model_version_id", str(encoder.model_version_id)),
                ("embedding_artifact_sha256", encoder.artifact_sha256),
            ):
                if name in config and config[name] != expected:
                    raise HTTPException(409, "The saved encoder identity has changed")
            deployment = reader.get(ModelDeployment, encoder.deployment_id)
            if deployment is None:
                raise HTTPException(409, "The saved encoder is no longer available")
            require_serving_intent(reader, deployment, capability="model.infer")
            yield reader, encoder


def require_contract_encoder(
    session: Session,
    config: dict[str, Any],
    *,
    actor_id: uuid.UUID | None,
    project_id: uuid.UUID,
    requester_authority: dict | None = None,
    contract_id: uuid.UUID | None = None,
    contract_version: int | None = None,
) -> None:
    """Revalidate M2 authority before fresh ANN or either durable cache can be read."""
    if str(config.get("embedding_provider") or "").strip() != "lodge_model_asset":
        if str(config.get("embedding_model_version") or "").startswith("model-asset-"):
            raise HTTPException(409, "The saved encoder namespace requires its model deployment")
        return
    with model_asset_reader(
        session,
        config,
        actor_id=actor_id,
        project_id=project_id,
        requester_authority=requester_authority,
        contract_id=contract_id,
        contract_version=contract_version,
    ):
        pass


def model_asset_embedder(
    session: Session,
    *,
    config: dict[str, Any],
    baked_version: str,
    actor_id: uuid.UUID | None = None,
    project_id: uuid.UUID | None = None,
    requester_authority: dict | None = None,
    contract_id: uuid.UUID | None = None,
    contract_version: int | None = None,
):
    """Reopen the governed requester reader on every call; never retain its Session."""
    from backend.modules.modeling.inference import admit_inference, execute_inference
    from backend.modules.ontology.identity_resolution.candidates.embedding_inputs import (
        EmbeddingBatch,
    )

    config = {**config, "embedding_model_version": baked_version}
    # A new worker attempt gets a new key; repeated batches in this callback replay.
    attempt = uuid.uuid4().hex
    with model_asset_reader(
        session,
        config,
        actor_id=actor_id,
        project_id=project_id,
        requester_authority=requester_authority,
        contract_id=contract_id,
        contract_version=contract_version,
    ):
        pass

    def embed_texts(
        texts: list[str], *, source_refs: list[dict] | None = None
    ) -> list[list[float]] | EmbeddingBatch:
        rows = [{"text": text} for text in texts]
        references = copy.deepcopy(source_refs)
        if contract_id is not None and references is None:
            raise HTTPException(409, "Entity embedding inputs require their saved source records")
        if references is not None and len(references) != len(rows):
            raise HTTPException(422, "Each entity embedding input requires its own source record")
        fingerprint = hashlib.sha256(
            json.dumps(
                {"rows": rows, "source_refs": references},
                sort_keys=True,
                separators=(",", ":"),
            ).encode()
        ).hexdigest()
        with model_asset_reader(
            session,
            config,
            actor_id=actor_id,
            project_id=project_id,
            requester_authority=requester_authority,
            contract_id=contract_id,
            contract_version=contract_version,
        ) as (
            reader,
            encoder,
        ):
            admission = admit_inference(
                reader,
                deployment_id=encoder.deployment_id,
                actor_id=None,
                idempotency_key=f"entity-embedding:{attempt}:{fingerprint}",
                rows=rows,
                source_refs=references,
            )
            reader.commit()
            response = admission.replay or execute_inference(admission.request_id)
        vectors: list[list[float]] = []
        for prediction in response.predictions:
            vector = prediction.get("embedding") if isinstance(prediction, dict) else None
            if not isinstance(vector, list) or len(vector) != EMBEDDING_DIMENSION:
                raise ValueError("Lodge M2 returned an invalid entity embedding")
            vectors.append([float(value) for value in vector])
        if references is not None:
            return EmbeddingBatch(vectors, [admission.request_id] * len(vectors))
        return vectors

    return embed_texts, baked_version
