"""System graph work must retain the exact entity fields disclosed to M2."""

import json
import uuid
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session, select

from backend.core.auth.local import LocalAuthProvider
from backend.core.middleware.authz_memo import AuthzMemoMiddleware
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.modeling.serving import ModelInferenceRequest
from backend.modules.assets import AssetKind
from backend.modules.modeling import inference
from backend.modules.object_storage import get_object_storage, project_storage_scope
from backend.modules.ontology.identity_resolution.candidates.entity_embedder import (
    entity_embedder_from_blocking_config,
)
from backend.modules.permissions.data_access.governance_worker import drain
from backend.modules.permissions.data_access.property_values import set_rule_properties
from backend.modules.permissions.data_access.tuples import AccessRequirements
from backend.tests.integration.access.test_model_snapshot_access import access_fixture as access_fixture
from backend.tests.integration.access.test_model_snapshot_access import iceberg_catalog as iceberg_catalog
from backend.tests.integration.access.test_model_snapshot_access import native_storage as native_storage
from backend.tests.integration.access.test_model_snapshot_access import storage as storage
from backend.tests.integration.access.test_model_snapshot_access import world as world
from backend.tests.support.entity_encoder_access import encoder_access as encoder_access
from backend.tests.support.entity_encoder_access import native_person, system_actor
from backend.tests.support.entity_encoder_input_runs import ordinary_m2_run
from backend.tests.support.entity_encoder_inputs import (
    _PRIVATE_TEXT,
    _capture_requests,
    _input_is_readable,
    _model_source_stays_readable,
    _protected_input,
    _provider,
    _refresh,
    _source,
)
from backend.tests.support.http_fixtures import _token_for

pytestmark = [pytest.mark.integration, pytest.mark.parametrize("world", ["native"], indirect=True)]


@pytest.mark.parametrize("property_only", [False, True])
def test_existing_serving_source_refs_reject_unreadable_entity_inputs(
    encoder_access, monkeypatch, property_only
):
    f = encoder_access
    entity_id, _ = _protected_input(f, property_only=property_only)
    assert not _input_is_readable(f, entity_id, property_only)
    _model_source_stays_readable(f)
    received = _provider(f, monkeypatch)
    with project_storage_scope(f.world.f.tenant, f.world.f.project):
        put = Mock(wraps=get_object_storage().put)
    monkeypatch.setattr(
        "backend.modules.modeling.inference_admission.get_object_storage",
        lambda: SimpleNamespace(put=put),
    )
    with (
        tenant_scope(f.world.f.tenant),
        native_person(f.requester, caller=f.caller),
        Session(f.world.engine) as reader,
    ):
        with pytest.raises(HTTPException) as denied:
            inference.admit_inference(
                reader,
                deployment_id=f.case.deployment,
                actor_id=f.requester,
                idempotency_key="explicit-protected-entity-input",
                rows=[{"text": _PRIVATE_TEXT}],
                source_refs=[_source(f, entity_id, property_only)],
            )
        assert denied.value.status_code == 403
    received.assert_not_called()
    put.assert_not_called()


@pytest.mark.parametrize("property_only", [False, True])
def test_system_m2_refresh_discloses_only_readable_rendered_fields(
    encoder_access, monkeypatch, property_only, tmp_path
):
    f = encoder_access
    entity_id, _ = _protected_input(f, property_only=property_only)
    assert not _input_is_readable(f, entity_id, property_only)
    _model_source_stays_readable(f)
    received = _provider(f, monkeypatch)
    if property_only:
        assert _refresh(f, monkeypatch)["embedded"] == 1
        _capture_requests(f, tmp_path)
        assert received.call_count == 1
        assert _PRIVATE_TEXT not in received.call_args.args[0]["rows"][0]["text"]
    else:
        with pytest.raises(HTTPException):
            _refresh(f, monkeypatch)
            _capture_requests(f, tmp_path)
        received.assert_not_called()


@pytest.mark.parametrize("property_only", [False, True])
def test_saved_m2_inference_keeps_entity_and_selected_property_input_floors(
    encoder_access, monkeypatch, property_only, tmp_path
):
    f = encoder_access
    entity_id, tuple_id = _protected_input(f, property_only=property_only)
    f.grant(f.world.f.first, f.world.f.second, f.world.f.marking)
    assert _input_is_readable(f, entity_id, property_only)
    received = _provider(f, monkeypatch)
    assert _refresh(f, monkeypatch)["embedded"] == 1
    _capture_requests(f, tmp_path)
    assert received.call_count == 1
    rendered = received.call_args.args[0]["rows"][0]["text"]
    assert (_PRIVATE_TEXT in rendered) is not property_only
    with Session(f.world.owner_engine) as owner:
        request = owner.exec(select(ModelInferenceRequest)).one()
        request_id = request.id
        with project_storage_scope(f.world.f.tenant, f.world.f.project):
            stored = json.loads(get_object_storage().get(request.input_object_key))
        assert stored["rows"][0]["text"] == rendered
        receipt = owner.execute(
            text(
                "SELECT sources,read_tuples FROM lodge_private.model_serving_intents "
                "WHERE subject_kind='inference' AND subject_id=:id"
            ),
            {"id": request_id},
        ).one()
    f.grant(f.world.f.first, f.world.f.second)
    assert not _input_is_readable(f, entity_id, property_only)
    _model_source_stays_readable(f)
    with (
        tenant_scope(f.world.f.tenant),
        native_person(f.requester, caller=f.caller),
        Session(f.world.engine) as reader,
    ):
        request = reader.get(ModelInferenceRequest, request_id)
        if property_only:
            assert inference._request_response(reader, request).predictions
        else:
            with pytest.raises(HTTPException) as denied:
                inference._request_response(reader, request)
            assert denied.value.status_code == 403
    assert (tuple_id in receipt.read_tuples) is not property_only
    assert _source(f, entity_id, False) in receipt.sources


@pytest.mark.parametrize("property_only", [False, True])
def test_actual_persisted_candidate_api_keeps_private_entity_input_access(
    encoder_access, monkeypatch, app, tmp_path, property_only
):
    f = encoder_access
    from backend.api.auth import dependencies
    from backend.core.db import session as sessions

    if property_only:
        with Session(f.world.owner_engine) as owner:
            entity = Entity(
                project_id=f.world.f.project,
                tenant_id=f.world.f.tenant,
                entity_type=f.contract.entity_type_name,
                canonical_name="Open candidate identity",
                properties={"private_note": _PRIVATE_TEXT},
            )
            owner.add(entity)
            owner.commit()
            private_id = entity.id
    else:
        private_id, _ = _protected_input(f, property_only=False)
    with Session(f.world.owner_engine) as owner:
        other = Entity(
            project_id=f.world.f.project,
            tenant_id=f.world.f.tenant,
            entity_type=f.contract.entity_type_name,
            canonical_name="Second complete identity for an actual ANN pair",
        )
        owner.add(other)
        owner.commit()
    f.grant(f.world.f.first, f.world.f.second, f.world.f.marking)
    _provider(f, monkeypatch)
    assert _refresh(f, monkeypatch)["embedded"] == 2
    run_id, candidate_ids = ordinary_m2_run(f, monkeypatch)
    _capture_requests(f, tmp_path)
    with Session(f.world.owner_engine) as owner:
        token = _token_for(owner.get(User, f.requester))

    def factory():
        return Session(f.world.engine)

    monkeypatch.setattr(sessions, "_session_factory", factory)
    monkeypatch.setattr(dependencies, "_auth_provider", LocalAuthProvider(session_factory=factory))
    app.add_middleware(AuthzMemoMiddleware)
    with TestClient(
        app,
        headers={"Authorization": "Bearer " + token, "X-Tenant-Id": str(f.world.f.tenant)},
    ) as client:
        path = f"/api/admin/entity-resolution-runs/{run_id}/candidates"
        before = client.get(path)
        (tmp_path / "candidate-before.json").write_bytes(before.content)
        assert before.status_code == 200
        assert {row["id"] for row in before.json()} == {str(value) for value in candidate_ids}
        if property_only:
            with Session(f.world.owner_engine) as owner:
                set_rule_properties(
                    owner,
                    f.world.f.project,
                    AssetKind.ENTITY,
                    private_id,
                    uuid.uuid4(),
                    {"private_note": AccessRequirements(markings=frozenset({f.world.f.marking}))},
                )
                owner.commit()
            drain(lambda: Session(f.world.owner_engine))
        f.grant(f.world.f.first, f.world.f.second)
        assert not _input_is_readable(f, private_id, property_only)
        if property_only:
            assert _input_is_readable(f, private_id, False)
        _model_source_stays_readable(f)
        after = client.get(path)
        (tmp_path / "candidate-after.json").write_bytes(after.content)
        assert after.status_code in {403, 404}


def test_same_text_different_entity_reference_cannot_replay_a_public_receipt(
    encoder_access, monkeypatch
):
    f = encoder_access
    private_id, _ = _protected_input(f, property_only=False)
    with Session(f.world.owner_engine) as owner:
        public = Entity(
            project_id=f.world.f.project,
            tenant_id=f.world.f.tenant,
            entity_type=f.contract.entity_type_name,
            canonical_name=_PRIVATE_TEXT,
        )
        owner.add(public)
        owner.commit()
        public_id = public.id
    assert not _input_is_readable(f, private_id, False)
    assert _input_is_readable(f, public_id, False)
    received = _provider(f, monkeypatch)
    with (
        system_actor(monkeypatch, f.world),
        Session(f.world.owner_engine) as owner,
    ):
        embed, _ = entity_embedder_from_blocking_config(
            f.config,
            session=owner,
            project_id=f.world.f.project,
            actor_id=uuid.UUID(f.case.user.user_id),
            requester_authority=f.authority,
            contract_id=f.contract.id,
            contract_version=f.contract.version,
        )
        public_ref = [_source(f, public_id, False)]
        first = embed([_PRIVATE_TEXT], source_refs=public_ref)
        with pytest.raises(HTTPException) as denied:
            embed([_PRIVATE_TEXT], source_refs=[_source(f, private_id, False)])
        assert denied.value.status_code == 403
        assert embed([_PRIVATE_TEXT], source_refs=public_ref) == first
    assert received.call_count == 1
    with Session(f.world.owner_engine) as owner:
        assert len(owner.exec(select(ModelInferenceRequest)).all()) == 1


def test_saved_m2_result_rechecks_a_property_that_was_actually_rendered(
    encoder_access, monkeypatch, tmp_path
):
    f = encoder_access
    with Session(f.world.owner_engine) as owner:
        entity = Entity(
            project_id=f.world.f.project,
            tenant_id=f.world.f.tenant,
            entity_type=f.contract.entity_type_name,
            canonical_name="Initially open entity",
            properties={"private_note": _PRIVATE_TEXT},
        )
        owner.add(entity)
        owner.commit()
        entity_id = entity.id
    received = _provider(f, monkeypatch)
    assert _input_is_readable(f, entity_id, True)
    assert _refresh(f, monkeypatch)["embedded"] == 1
    _capture_requests(f, tmp_path)
    assert _PRIVATE_TEXT in received.call_args.args[0]["rows"][0]["text"]
    with Session(f.world.owner_engine) as owner:
        request_id = owner.exec(select(ModelInferenceRequest.id)).one()
        set_rule_properties(
            owner,
            f.world.f.project,
            AssetKind.ENTITY,
            entity_id,
            uuid.uuid4(),
            {"private_note": AccessRequirements(markings=frozenset({f.world.f.marking}))},
        )
        owner.commit()
    drain(lambda: Session(f.world.owner_engine))
    assert _input_is_readable(f, entity_id, False)
    assert not _input_is_readable(f, entity_id, True)
    _model_source_stays_readable(f)
    with (
        tenant_scope(f.world.f.tenant),
        native_person(f.requester, caller=f.caller),
        Session(f.world.engine) as reader,
    ):
        with pytest.raises(HTTPException) as denied:
            inference._request_response(reader, reader.get(ModelInferenceRequest, request_id))
        assert denied.value.status_code == 403
