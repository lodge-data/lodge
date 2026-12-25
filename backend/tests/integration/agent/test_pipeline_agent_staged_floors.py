"""Actual staged shell inputs retain old floors and refuse forged cached evidence."""

import json
import uuid

import pytest

from backend.core.agent.agent_project_assets import record_generated_file_asset
from backend.core.agent.run_python.input_staging import stage_conversation_inputs
from backend.core.auth.base import AuthUser
from backend.core.files import create_file_asset
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.automation import AgentProjectAsset
from backend.modules.assets import AssetKind
from backend.modules.managed_pipelines.errors import ManagedPipelineValidationError
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.permissions.data_access.contributions import set_source_contributions
from backend.modules.permissions.data_access.operation_requirements import set_rule_operations
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.integration.agent.test_pipeline_agent_sql_floors import _agent
from backend.tests.integration.pipelines.test_pipeline_artifact_floors import _declassify
from backend.tests.support.guest_access import owner_role

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("restriction", ["read", "export"])
def test_actual_staged_file_retains_old_floor_and_binds_cached_bytes(
    db_session,
    project,
    admin_user,
    admin_client,
    session_factory,
    monkeypatch,
    tmp_path,
    restriction,
):
    storage = LocalFilesystemBackend(tmp_path / "storage")
    monkeypatch.setattr("backend.core.files.persistence.get_object_storage", lambda: storage)
    monkeypatch.setattr("backend.api.files.common.get_object_storage", lambda: storage)
    monkeypatch.setattr(
        "backend.core.agent.run_python.input_staging.get_object_storage", lambda: storage
    )
    workdir = tmp_path / "workbench" / "root"
    (workdir / "inputs").mkdir(parents=True)
    admin_client.headers["X-Tenant-Id"] = str(project.tenant_id)
    actor = AccessPrincipal("user", str(project.owner_id))
    with tenant_scope(project.tenant_id), principal_scope(actor):
        _, entity, conversation, node, keys, rule, grant = _agent(
            db_session, project, admin_user, session_factory, restriction
        )
        source = create_file_asset(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            created_by=project.owner_id,
            data=b"%PDF-1.7\nOriginal\n%%EOF",
            filename="source.pdf",
            content_type="application/pdf",
        )
        db_session.add(
            AgentProjectAsset(
                project_id=project.id,
                tenant_id=project.tenant_id,
                conversation_id=conversation.id,
                asset_kind="file",
                asset_id=source.id,
                display_name="source.pdf",
                created_by=project.owner_id,
            )
        )
        requirement = AccessRequirements(
            frozenset({ScopeRequirement(keys.dimension, frozenset({keys.keys["approved"]}))})
        )
        classification = uuid.uuid4()
        with owner_role(db_session):
            if restriction == "read":
                set_source_contributions(
                    db_session,
                    project.id,
                    source_kind="direct",
                    source_id=classification,
                    contributions=[(AssetKind.FILE, source.id, requirement)],
                )
            else:
                set_rule_operations(
                    db_session,
                    project.id,
                    AssetKind.FILE,
                    source.id,
                    classification,
                    frozenset({"export"}),
                    requirement,
                    {},
                )
        db_session.commit()
        caller = AuthUser(
            user_id=str(project.owner_id),
            email=admin_user.email,
            display_name=admin_user.display_name,
            tenant_id=project.tenant_id,
            is_admin=True,
        )

        def stage():
            return stage_conversation_inputs(
                session_factory=session_factory,
                project_id=project.id,
                user_or_id=caller,
                conversation_id=conversation.id,
                workdir=workdir,
            )

        staged = stage()
        assert len(staged) == 1
        path = workdir / staged[0]["path"]
        original = path.read_bytes()
        assert b"Original" in original
        assert stage() == []
        manifest_path = workdir.parent / "staging_manifest.json"
        saved = manifest_path.read_text()
        stripped = json.loads(saved)
        stripped[str(source.id)].pop("access_evidence")
        manifest_path.write_text(json.dumps(stripped))
        with pytest.raises(
            ManagedPipelineValidationError, match="matching original access evidence"
        ):
            stage()
        assert path.read_bytes() == original
        manifest_path.write_text(saved)
        path.write_bytes(original.replace(b"Original", b"Modified"))
        with pytest.raises(
            ManagedPipelineValidationError, match="matching original access evidence"
        ):
            stage()
        assert b"Modified" in path.read_bytes()
        path.write_bytes(original)
        file, _, _ = record_generated_file_asset(
            db_session,
            conversation_id=conversation.id,
            project_id=project.id,
            tenant_id=project.tenant_id,
            actor_id=project.owner_id,
            content=path.read_bytes(),
            filename="derived.pdf",
            content_type="application/pdf",
        )
        db_session.commit()
        identity = file.id
        with owner_role(db_session):
            if restriction == "read":
                set_source_contributions(
                    db_session,
                    project.id,
                    source_kind="direct",
                    source_id=classification,
                    contributions=[(AssetKind.FILE, source.id, None)],
                )
            else:
                set_rule_operations(
                    db_session,
                    project.id,
                    AssetKind.FILE,
                    source.id,
                    classification,
                    frozenset(),
                    AccessRequirements(),
                    {},
                )
        _declassify(db_session, project, entity, restriction, rule, grant)
        if restriction == "read":
            with pytest.raises(ManagedPipelineValidationError, match="cannot read"):
                stage()
        else:
            assert all(entry["path"] != staged[0]["path"] for entry in stage())
        assert path.read_bytes() == original
    url = f"/api/projects/{project.id}/files/{identity}/content"
    assert admin_client.get(url).status_code == (404 if restriction == "read" else 200)
    assert admin_client.get(url + "?download=true").status_code == (
        404 if restriction == "read" else 403
    )
