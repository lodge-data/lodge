"""A readable inference UUID cannot substitute another project, branch or version."""

import uuid

import pytest
from fastapi import HTTPException
from sqlalchemy import text
from sqlmodel import Session, select

from backend.models.knowledge.entity_embeddings import EntityEmbedding
from backend.models.modeling.lifecycle import ModelVersion
from backend.models.modeling.serving import ModelInferenceRequest
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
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
from backend.tests.integration.modeling.test_entity_encoder_consumed_context import _ann, _setup
from backend.tests.support.entity_encoder_access import encoder_access as encoder_access

pytestmark = [pytest.mark.integration, pytest.mark.parametrize("world", ["native"], indirect=True)]


@pytest.mark.parametrize("mismatch", ["project", "branch", "version"])
def test_actual_cached_vector_refuses_a_linked_request_from_another_scope_or_version(
    encoder_access, monkeypatch, mismatch
):
    f = encoder_access
    _setup(f, monkeypatch)
    before = _ann(f, monkeypatch)
    assert before.pair_keys
    with Session(f.world.owner_engine) as owner:
        request_id = owner.exec(select(EntityEmbedding.inference_request_id)).first()
        request = owner.get(ModelInferenceRequest, request_id)
        original = (request.project_id, request.project_branch_id, request.model_version_id)
        if mismatch == "project":
            other = Project(
                tenant_id=f.world.f.tenant, name="Other inference scope", owner_id=f.requester
            )
            column = "project_id"
        elif mismatch == "branch":
            other = ProjectBranch(
                tenant_id=f.world.f.tenant,
                project_id=f.world.f.project,
                name="Other inference branch",
                created_by=f.requester,
            )
            column = "project_branch_id"
        else:
            source = owner.get(ModelVersion, f.case.version)
            values = source.model_dump()
            values.update(
                id=uuid.uuid4(),
                version=source.version + 100,
                source_kind="uploaded_artifact",
                training_run_id=None,
                state="candidate",
            )
            other = ModelVersion(**values)
            column = "model_version_id"
        owner.add(other)
        owner.flush()
        other_id = other.id
        owner.execute(
            text(f"UPDATE model_inference_requests SET {column}=:other WHERE id=:request"),
            {"other": other_id, "request": request_id},
        )
        owner.commit()
    try:
        with pytest.raises(HTTPException) as denied:
            _ann(f, monkeypatch)
        assert denied.value.status_code in {403, 404, 409}
    finally:
        with Session(f.world.owner_engine) as owner:
            owner.execute(
                text(
                    "UPDATE model_inference_requests SET project_id=:project, "
                    "project_branch_id=:branch,model_version_id=:version WHERE id=:request"
                ),
                {
                    "project": original[0],
                    "branch": original[1],
                    "version": original[2],
                    "request": request_id,
                },
            )
            owner.delete(owner.get(type(other), other_id))
            owner.commit()
    assert _ann(f, monkeypatch).pair_keys
