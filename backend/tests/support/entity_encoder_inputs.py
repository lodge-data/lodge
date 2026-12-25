"""Controlled entity input and complete serving evidence for M2 access tests."""

import json
import uuid
from unittest.mock import Mock

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session, select

from backend.core.middleware.tenant_context import tenant_scope
from backend.models.knowledge.entities import Entity
from backend.models.modeling.lifecycle import ModelVersion
from backend.models.modeling.serving import ModelInferenceRequest
from backend.modules.assets import AssetKind
from backend.modules.modeling import inference
from backend.modules.modeling.snapshot_access import require_version
from backend.modules.object_storage import get_object_storage, project_storage_scope
from backend.modules.ontology.identity_resolution.candidates.embedding_reconciliation import (
    refresh_contract_entity_embeddings,
)
from backend.modules.permissions.data_access.governance_worker import drain
from backend.modules.permissions.data_access.property_values import set_rule_properties
from backend.modules.permissions.data_access.store import intern_requirements
from backend.modules.permissions.data_access.tuples import AccessRequirements
from backend.tests.support.entity_encoder_access import native_person, system_actor

_PRIVATE_TEXT = "Complete confidential entity input retained without abbreviation"


def _protected_input(f, *, property_only):
    requirement = AccessRequirements(markings=frozenset({f.world.f.marking}))
    with Session(f.world.owner_engine) as owner:
        entity = Entity(
            project_id=f.world.f.project,
            tenant_id=f.world.f.tenant,
            entity_type=f.contract.entity_type_name,
            canonical_name="Open entity identity" if property_only else _PRIVATE_TEXT,
            properties={"private_note": _PRIVATE_TEXT} if property_only else {},
        )
        owner.add(entity)
        owner.flush()
        tuple_id = intern_requirements(owner, f.world.f.project, requirement)
        if property_only:
            set_rule_properties(
                owner,
                f.world.f.project,
                AssetKind.ENTITY,
                entity.id,
                uuid.uuid4(),
                {"private_note": requirement},
            )
        else:
            owner.execute(
                text("UPDATE entities SET own_access_tuple_id=:tuple WHERE id=:id"),
                {"tuple": tuple_id, "id": entity.id},
            )
        owner.commit()
        identifier = entity.id
    if property_only:
        drain(lambda: Session(f.world.owner_engine))
    return identifier, tuple_id


def _source(f, entity_id, property_only):
    return {
        "asset_kind": "entity",
        "asset_id": str(entity_id),
        "properties": ["private_note"] if property_only else [],
    }


def _input_is_readable(f, entity_id, property_only):
    with (
        tenant_scope(f.world.f.tenant),
        native_person(f.requester, caller=f.caller),
        Session(f.world.engine) as reader,
    ):
        try:
            reader.execute(
                text(
                    "SELECT lodge_pipeline_snapshot_source_evidence("
                    ":project,CAST(:sources AS jsonb))"
                ),
                {
                    "project": f.world.f.project,
                    "sources": json.dumps([_source(f, entity_id, property_only)]),
                },
            ).all()
        except DBAPIError:
            return False
    return True


def _model_source_stays_readable(f):
    with (
        tenant_scope(f.world.f.tenant),
        native_person(f.requester, caller=f.caller),
        Session(f.world.engine) as reader,
    ):
        assert require_version(reader, reader.get(ModelVersion, f.case.version))["read_tuples"]


def _provider(f, monkeypatch):
    received = Mock()

    class Client:
        def __init__(self, _config):
            pass

        def predict(self, **kwargs):
            assert set(kwargs["payload"]) == {"request_id", "deployment_id", "rows"}
            received(kwargs["payload"])
            return {
                "request_id": kwargs["payload"]["request_id"],
                "deployment_id": str(f.case.deployment),
                "model_version_id": str(f.case.version),
                "predictions": [
                    {"embedding": [1.0] + [0.0] * 1023} for _ in kwargs["payload"]["rows"]
                ],
                "telemetry": {"cold_start": False, "model_load_ms": 0, "inference_ms": 1},
            }, "controlled-input-floor-provider"

    monkeypatch.setattr(inference, "AzureModelInferenceClient", Client)
    return received


def _capture_requests(f, directory):
    evidence = []
    with Session(f.world.owner_engine) as owner:
        requests = owner.exec(select(ModelInferenceRequest)).all()
        for request in requests:
            receipt = (
                owner.execute(
                    text(
                        "SELECT sources,read_tuples,export_tuples FROM "
                        "lodge_private.model_serving_intents "
                        "WHERE subject_kind='inference' AND subject_id=:id"
                    ),
                    {"id": request.id},
                )
                .mappings()
                .one()
            )
            with project_storage_scope(f.world.f.tenant, f.world.f.project):
                inputs = json.loads(get_object_storage().get(request.input_object_key))
                outputs = (
                    json.loads(get_object_storage().get(request.output_object_key))
                    if request.output_object_key
                    else None
                )
            evidence.append(
                {
                    "request": request.model_dump(mode="json"),
                    "receipt": dict(receipt),
                    "inputs": inputs,
                    "outputs": outputs,
                }
            )
    (directory / "model-input-evidence.json").write_text(
        json.dumps(evidence, default=str, indent=2) + "\n"
    )


def _refresh(f, monkeypatch):
    from backend.modules.ontology.identity_resolution.candidates import (
        embedding_inputs,
        embedding_refresh,
    )

    adaptive = embedding_inputs.embed_texts_adaptively

    def without_waits(embed, texts, **_kwargs):
        return adaptive(
            embed,
            texts,
            split_retry_delay=0,
            singleton_retry_delays=(),
            sleep=lambda _seconds: None,
            source_refs=_kwargs.get("source_refs"),
        )

    monkeypatch.setattr(embedding_refresh, "embed_texts_adaptively", without_waits)
    with (
        system_actor(monkeypatch, f.world, "run_entity_embedding_reconcile_actor"),
        Session(f.world.owner_engine) as owner,
    ):
        stats = refresh_contract_entity_embeddings(
            owner,
            project_id=f.world.f.project,
            tenant_id=f.world.f.tenant,
            contract=f.contract,
            actor_id=uuid.UUID(f.case.user.user_id),
            requester_authority=f.authority,
        )
        owner.commit()
        return stats
