"""M2-derived reviewed outcomes retain the source floor of their actual resolution run."""

import uuid

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session, select

from backend.core.auth.local import LocalAuthProvider
from backend.core.middleware.authz_memo import AuthzMemoMiddleware
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.role_definitions import RoleDefinition
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_resolution_decisions import (
    EntityMergeHistory,
    EntityResolutionDecision,
)
from backend.models.knowledge.identity_resolution import EntityResolutionRun
from backend.modules.ontology.identity_resolution.model_result_access import (
    require_resolution_run_model_reads,
)
from backend.modules.ontology.identity_resolution.model_result_origin import MODEL_RESULT_ORIGIN
from backend.modules.permissions.tenant_roles import grant_tenant_role
from backend.tests.integration.access.test_model_snapshot_access import (
    access_fixture as access_fixture,
)
from backend.tests.integration.access.test_model_snapshot_access import (
    iceberg_catalog as iceberg_catalog,
)
from backend.tests.integration.access.test_model_snapshot_access import (
    native_storage as native_storage,
)
from backend.tests.integration.access.test_model_snapshot_access import storage as storage
from backend.tests.integration.access.test_model_snapshot_access import world as world
from backend.tests.support.entity_encoder_access import encoder_access as encoder_access
from backend.tests.support.entity_encoder_access import native_person
from backend.tests.support.entity_encoder_input_runs import ordinary_m2_run
from backend.tests.support.entity_encoder_inputs import (
    _PRIVATE_TEXT,
    _input_is_readable,
    _protected_input,
    _provider,
    _refresh,
)
from backend.tests.support.http_fixtures import _token_for

pytestmark = [pytest.mark.integration, pytest.mark.parametrize("world", ["native"], indirect=True)]


@pytest.mark.parametrize("surface", ["decisions", "corrections", "stats", "history"])
def test_reviewed_m2_outcomes_cannot_outlive_their_consumed_input_floor(
    app, encoder_access, monkeypatch, tmp_path, surface
):
    f = encoder_access
    from backend.api.auth import dependencies
    from backend.core.db import session as sessions

    entity_id, private_tuple = _protected_input(f, property_only=False)
    with Session(f.world.owner_engine) as owner:
        owner.execute(
            text("UPDATE entities SET own_access_tuple_id=NULL WHERE id=:id"), {"id": entity_id}
        )
        owner.add(
            Entity(
                project_id=f.world.f.project,
                tenant_id=f.world.f.tenant,
                entity_type=f.contract.entity_type_name,
                canonical_name=_PRIVATE_TEXT
                if surface == "history"
                else "Other complete review input",
            )
        )
        role = RoleDefinition(
            tenant_id=f.world.f.tenant,
            scope="tenant",
            key=f"m2-review-{uuid.uuid4().hex}",
            name="Resolution reviewer",
            capabilities=["tenant.ontology.manage"],
        )
        owner.add(role)
        owner.flush()
        grant_tenant_role(
            owner,
            tenant_id=f.world.f.tenant,
            role_id=role.id,
            user_id=f.requester,
            principal_kind="user",
        )
        owner.commit()
        role_id = role.id
    received = _provider(f, monkeypatch)
    assert _refresh(f, monkeypatch)["embedded"] == 2
    f.grant(f.world.f.first, f.world.f.second, f.world.f.marking)
    with Session(f.world.owner_engine) as owner:
        owner.execute(
            text("UPDATE entities SET own_access_tuple_id=:tuple WHERE id=:id"),
            {"tuple": private_tuple, "id": entity_id},
        )
        owner.commit()
    run_id, _ = ordinary_m2_run(f, monkeypatch)
    with Session(f.world.owner_engine) as owner:
        decisions = owner.exec(
            select(EntityResolutionDecision).where(
                EntityResolutionDecision.resolution_run_id == run_id
            )
        ).all()
        assert decisions
        decision_id = decisions[0].id
        assert decisions[0].predicted_confidence is not None
        assert decisions[0].prediction_metadata
        original_origin = decisions[0].prediction_metadata[MODEL_RESULT_ORIGIN]
        assert owner.get(User, f.requester).is_admin is False
        token = _token_for(owner.get(User, f.requester))

    def factory():
        return Session(f.world.engine)

    monkeypatch.setattr(sessions, "_session_factory", factory)
    monkeypatch.setattr(dependencies, "_auth_provider", LocalAuthProvider(session_factory=factory))
    app.add_middleware(AuthzMemoMiddleware)
    try:
        with TestClient(
            app, headers={"Authorization": "Bearer " + token, "X-Tenant-Id": str(f.world.f.tenant)}
        ) as client:
            review_body = {"note": "Reviewed complete outcome"}
            if surface == "history":
                action = "accept"
                review_body["keeper_entity_id"] = str(entity_id)
            else:
                action = "reject"
                review_body.update(protected=False, prediction_metadata={MODEL_RESULT_ORIGIN: None})
            reviewed = client.post(
                f"/api/admin/entity-resolution-decisions/{decision_id}/{action}", json=review_body
            )
            assert reviewed.status_code == 200, reviewed.text
            if surface == "history":
                # The merge queues an access recompute; until it commits, reads use the
                # access already committed, which still admits this reviewer.
                assert reviewed.json()["type"] == "review_result"
                assert reviewed.json()["decision"]["id"] == str(decision_id)
            assert MODEL_RESULT_ORIGIN not in reviewed.text
            with Session(f.world.owner_engine) as owner:
                assert (
                    owner.get(EntityResolutionDecision, decision_id).prediction_metadata[
                        MODEL_RESULT_ORIGIN
                    ]
                    == original_origin
                )
                if surface == "history":
                    assert owner.get(EntityResolutionDecision, decision_id).status == "accepted"
                    history = owner.exec(
                        select(EntityMergeHistory).where(
                            EntityMergeHistory.decision_id == decision_id
                        )
                    ).one()
                    assert (
                        history.relationship_rebase_summary[MODEL_RESULT_ORIGIN] == original_origin
                    )
            path = "/api/admin/entity-resolution-decisions"
            if surface == "corrections":
                path += "/corrections/export"
            elif surface == "stats":
                path += "/stats"
            elif surface == "history":
                path += f"/{decision_id}/history"
            params = {"project_id": str(f.world.f.project)}
            before = client.get(path, params=params)
            (tmp_path / f"{surface}-before.json").write_bytes(before.content)
            assert before.status_code == 200, before.text
            if surface not in {"stats", "history"}:
                assert str(decision_id) in before.text
            with Session(f.world.owner_engine) as owner:
                owner.execute(
                    text("UPDATE entities SET own_access_tuple_id=NULL WHERE id=:id"),
                    {"id": entity_id},
                )
                owner.commit()
            f.grant(f.world.f.first, f.world.f.second)
            assert _input_is_readable(f, entity_id, False)
            with (
                tenant_scope(f.world.f.tenant),
                native_person(f.requester, caller=f.caller),
                Session(f.world.engine) as reader,
            ):
                with pytest.raises(HTTPException) as denied:
                    require_resolution_run_model_reads(
                        reader, [reader.get(EntityResolutionRun, run_id)], user=f.caller
                    )
                assert denied.value.status_code == 403
            after = client.get(path, params=params)
            (tmp_path / f"{surface}-after.json").write_bytes(after.content)
            assert after.status_code in {403, 404}, after.text
            refused = client.post(
                f"/api/admin/entity-resolution-decisions/{decision_id}/reject",
                json={"note": "Unadmitted replacement review", "protected": False},
            )
            assert refused.status_code in {403, 404}, refused.text
            with Session(f.world.owner_engine) as owner:
                assert owner.get(EntityResolutionDecision, decision_id).decision_note == (
                    "Reviewed complete outcome"
                )
        assert received.call_count == 1
    finally:
        with Session(f.world.owner_engine) as owner:
            owner.execute(text("DELETE FROM tenant_role_grants WHERE role_id=:id"), {"id": role_id})
            owner.delete(owner.get(RoleDefinition, role_id))
            owner.commit()
