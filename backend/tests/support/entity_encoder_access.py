"""Pinned M2 with distinct ordinary model creator and queued-job requester."""

import os
import uuid
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.auth.base import AuthUser
from backend.core.auth.request_identity import stamp_verified_http_caller
from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.core.middleware.principal_context import (
    AccessPrincipal,
    get_access_principal,
    principal_scope,
    request_principal_scope,
)
from backend.models.access.role_definitions import RoleDefinition
from backend.models.access.users import User
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.modeling.cards import ModelCardRevision
from backend.models.modeling.lifecycle import ModelAsset
from backend.modules.permissions.data_access.store import replace_principal_grants
from backend.modules.permissions.members import add_member_with_role_id
from backend.tests.support.database_fixtures import _seed_builtin_roles
from backend.tests.support.model_serving_access import serving_case
from backend.workers import access_context


@contextmanager
def native_person(actor_id, *, caller=None):
    with request_principal_scope(), principal_scope(AccessPrincipal("user", str(actor_id))):
        stamp_verified_http_caller(
            caller
            or AuthUser(
                user_id=str(actor_id),
                email="native-fixture@example.test",
                display_name="Native person",
            )
        )
        yield


@contextmanager
def system_actor(monkeypatch, world, actor_name="run_entity_resolution_actor"):
    """Enter the actual reviewed middleware path, including its principal reset."""
    monkeypatch.setattr(access_context, "_worker_pid", os.getpid())
    monkeypatch.setattr(
        "backend.workers.runtime.get_session",
        lambda: Session(world.engine if get_access_principal() else world.owner_engine),
    )
    middleware = access_context.WorkerAccessMiddleware()
    message = SimpleNamespace(actor_name=actor_name, options={})
    with principal_scope(None):
        middleware.before_process_message(None, message)
        try:
            assert access_context.system_access_active()
            yield
            assert get_access_principal() is None
            assert access_context.system_access_active()
        finally:
            middleware.after_process_message(None, message)


@contextmanager
def model_requester(world, case):
    """A non-admin project member who may use the case's model, with an approved card."""
    grant_source = uuid.uuid4()
    with Session(world.owner_engine) as owner:
        requester = User(
            tenant_id=world.f.tenant,
            email=f"model-requester-{uuid.uuid4()}@example.test",
            display_name="Resolution requester",
            is_admin=False,
            is_active=True,
        )
        owner.add(requester)
        owner.flush()
        _seed_builtin_roles(owner, world.f.tenant)
        role = RoleDefinition(
            tenant_id=world.f.tenant,
            project_id=world.f.project,
            key=f"model-authorizer-{uuid.uuid4().hex[:12]}",
            name="Model authorizer",
            capabilities=sorted(
                BUILTIN_ROLE_CAPABILITIES["editor"]
                | {
                    "ontology.identity_resolution.configure",
                    "ontology.workspace.administer",
                }
            ),
            grants_project_read=True,
        )
        owner.add(role)
        owner.flush()
        add_member_with_role_id(
            owner, project_id=world.f.project, user_id=requester.id, role_id=role.id
        )
        card = ModelCardRevision(
            tenant_id=world.f.tenant,
            project_id=world.f.project,
            model_id=case.model,
            model_version_id=case.version,
            revision=1,
            review_status="approved",
            summary="Model access regression fixture",
            intended_uses=[],
            out_of_scope_uses=[],
            limitations=[],
            ethical_considerations=[],
            owners=[],
            tags=[],
            evidence_snapshot={},
            created_by=uuid.UUID(case.user.user_id),
            approved_by=uuid.UUID(case.user.user_id),
            approved_at=utcnow(),
        )
        owner.add(card)
        owner.commit()
        requester_id, card_id = requester.id, card.id
        caller = AuthUser(
            user_id=str(requester.id),
            email=requester.email,
            display_name=requester.display_name,
            tenant_id=requester.tenant_id,
        )

    def grant(*keys):
        with Session(world.owner_engine) as owner:
            replace_principal_grants(
                owner,
                world.f.project,
                AccessPrincipal("user", str(requester_id)),
                source_kind="direct",
                source_id=grant_source,
                key_ids=list(keys),
            )
            owner.commit()

    grant(world.f.first, world.f.second)
    try:
        yield SimpleNamespace(id=requester_id, caller=caller, grant=grant, card=card_id)
    finally:
        with Session(world.owner_engine) as owner:
            owner.execute(
                text(
                    "DELETE FROM asset_edges WHERE tenant_id=:tenant "
                    "AND created_by IN (:source_actor,:requester)"
                ),
                {
                    "tenant": world.f.tenant,
                    "source_actor": uuid.UUID(case.user.user_id),
                    "requester": requester_id,
                },
            )
            owner.execute(
                text("DELETE FROM domain_events WHERE actor_id=:requester"),
                {"requester": requester_id},
            )
            owner.execute(
                text(
                    "DELETE FROM model_inference_requests "
                    "WHERE model_id=:model AND requested_by=:requester"
                ),
                {"model": case.model, "requester": requester_id},
            )
            owner.delete(owner.get(User, requester_id))
            owner.commit()


@pytest.fixture
def encoder_access(world, monkeypatch):
    with (
        serving_case(world, monkeypatch, managed=True, retain_training_source=True) as case,
        model_requester(world, case) as person,
    ):
        with Session(world.owner_engine) as owner:
            model = owner.get(ModelAsset, case.model)
            model.release_policy = {
                "entity_encoder": {"enabled": True, "served_model_id": "reviewed-encoder"}
            }
            input_entity = Entity(
                tenant_id=world.f.tenant,
                project_id=world.f.project,
                entity_type="encoder-direct-input",
                canonical_name="Complete entity input",
            )
            owner.add_all([model, input_entity])
            owner.commit()
            input_ref = {"asset_kind": "entity", "asset_id": str(input_entity.id), "properties": []}
        config = {
            "blocking_rules": ["embedding_ann"],
            "embedding_provider": "lodge_model_asset",
            "embedding_project_id": str(world.f.project),
            "embedding_deployment_id": str(case.deployment),
            "embedding_model_asset_id": str(case.model),
            "embedding_model_version_id": str(case.version),
            "embedding_model_version": f"model-asset-{case.version}-{'a' * 12}",
            "embedding_model": "reviewed-encoder",
            "embedding_artifact_sha256": "a" * 64,
        }
        from backend.modules.ontology.identity_resolution.contract_admin import supersede_contract
        from backend.modules.ontology.identity_resolution.model_delegation import (
            read_contract_model_delegation,
        )

        with native_person(person.id, caller=person.caller), Session(world.owner_engine) as owner:
            contract = supersede_contract(
                owner,
                tenant_id=world.f.tenant,
                project_id=world.f.project,
                entity_type_name="encoder-requester-probe",
                current=None,
                strategy="probabilistic_auto",
                splink_blocking_config=config,
                metadata_json={},
                created_by=person.id,
                updated_by=person.id,
            )
            owner.commit()
            authority = read_contract_model_delegation(contract)
            assert authority is not None
            owner.expunge(contract)
        yield SimpleNamespace(
            world=world,
            case=case,
            requester=person.id,
            caller=person.caller,
            grant=person.grant,
            authority=authority,
            contract=contract,
            config=config,
            input_ref=input_ref,
        )
