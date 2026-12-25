"""Compatible preparation precedes converged-runtime Model Asset encoder activation."""

import pytest
from alembic import command
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session, select

from backend.core.auth.local import LocalAuthProvider
from backend.core.middleware.authz_memo import AuthzMemoMiddleware
from backend.migrations.release import preparation_target
from backend.models.access.role_definitions import RoleDefinition
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_embeddings import EntityEmbedding
from backend.models.knowledge.identity_resolution import EntityResolutionContract
from backend.modules.ontology.identity_resolution.candidates.embedding_refresh import (
    refresh_entity_embeddings,
)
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
from backend.tests.support.entity_encoder_input_runs import ordinary_m2_run
from backend.tests.support.entity_encoder_inputs import _provider
from backend.tests.support.historical_access import migration_config
from backend.tests.support.http_fixtures import _token_for
from backend.tests.support.isolated_reader_fixtures import db_session as db_session
from backend.tests.support.isolated_reader_fixtures import engine as engine
from backend.tests.support.isolated_reader_fixtures import owner_engine as owner_engine
from backend.tests.support.isolated_reader_fixtures import (
    reader_database_template as reader_database_template,
)
from backend.tests.support.isolated_reader_fixtures import (
    reader_database_url as reader_database_url,
)

pytestmark = [pytest.mark.integration, pytest.mark.parametrize("world", ["native"], indirect=True)]


def test_preparation_serves_generic_embeddings_but_native_m2_waits_for_convergence(
    app, encoder_access, monkeypatch
):
    f = encoder_access
    from backend.api.auth import dependencies
    from backend.core.db import session as sessions

    config = migration_config(f.world.owner_engine)

    def factory():
        return Session(f.world.engine)

    monkeypatch.setattr(sessions, "_session_factory", factory)
    monkeypatch.setattr(dependencies, "_auth_provider", LocalAuthProvider(session_factory=factory))
    app.add_middleware(AuthzMemoMiddleware)
    with Session(f.world.owner_engine) as owner:
        role_id = owner.scalar(
            text("SELECT role_id FROM project_members WHERE project_id=:p AND user_id=:u"),
            {"p": f.world.f.project, "u": f.requester},
        )
        role = owner.get(RoleDefinition, role_id)
        role.capabilities = sorted(set(role.capabilities) | {"ontology.schema.write"})
        owner.add(role)
        owner.add_all(
            [
                Entity(
                    project_id=f.world.f.project,
                    tenant_id=f.world.f.tenant,
                    entity_type=f.contract.entity_type_name,
                    canonical_name=name,
                )
                for name in ("First complete activation input", "Second complete activation input")
            ]
        )
        generic = Entity(
            project_id=f.world.f.project,
            tenant_id=f.world.f.tenant,
            entity_type="generic-activation",
            canonical_name="Complete generic input",
        )
        owner.add(generic)
        owner.commit()
        token = _token_for(owner.get(User, f.requester))
        generic_id = generic.id
        before = owner.exec(select(EntityResolutionContract.id)).all()
    received = _provider(f, monkeypatch)
    # Later revisions refuse to be rolled back. The release gate reads only the recorded
    # revision, so this database's own copy records the prepared release.
    command.stamp(config, "0754")
    assert preparation_target(config) == "0754a"
    command.stamp(config, preparation_target(config))
    with Session(f.world.owner_engine) as owner:
        assert owner.scalar(text("SELECT version_num FROM alembic_version")) == "0754a"
        stats = refresh_entity_embeddings(
            owner,
            lambda texts: [[1.0] + [0.0] * 1023 for _ in texts],
            project_id=f.world.f.project,
            tenant_id=f.world.f.tenant,
            entity_type_name="generic-activation",
            model_version="gemini-embedding-activation-proof",
        )
        owner.commit()
        assert stats["embedded"] == 1
        vector = owner.exec(
            select(EntityEmbedding).where(EntityEmbedding.entity_id == generic_id)
        ).one()
        assert vector.inference_request_id is None
    with TestClient(
        app,
        headers={"Authorization": "Bearer " + token, "X-Tenant-Id": str(f.world.f.tenant)},
    ) as client:
        response = client.post(
            "/api/admin/entity-resolution-contracts",
            json={
                "project_id": str(f.world.f.project),
                "entity_type_name": f.contract.entity_type_name,
                "strategy": "probabilistic_auto",
                "splink_blocking_config": f.config,
                "qa_sample_size": 0,
                "metadata_json": {
                    "binary_fs_scorer": {
                        "enabled": True,
                        "acknowledged_binary_entity_type": True,
                        "comparisons": [{"field": "canonical_name"}],
                    }
                },
            },
        )
        assert response.status_code == 409, response.text
        assert "runtime activation" in response.text
    with Session(f.world.owner_engine) as owner:
        assert owner.exec(select(EntityResolutionContract.id)).all() == before
    received.assert_not_called()
    command.stamp(config, "head")
    run_id, candidates = ordinary_m2_run(f, monkeypatch)
    assert run_id and candidates
    assert received.call_count == 1
    with Session(f.world.owner_engine) as owner:
        rows = owner.exec(
            select(EntityEmbedding).where(EntityEmbedding.entity_id != generic_id)
        ).all()
        assert len(rows) == 2 and all(row.inference_request_id for row in rows)
