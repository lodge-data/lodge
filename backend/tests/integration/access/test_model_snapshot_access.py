"""Stored model values retain the complete input floor captured before execution."""

from __future__ import annotations

import hashlib
import os
import uuid
from contextlib import contextmanager
from dataclasses import dataclass

import pytest
from fastapi import HTTPException, Response
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.config import settings
from backend.core.auth.base import AuthUser
from backend.core.middleware.principal_context import get_access_principal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import project_branch_scope
from backend.core.tables.access.governor import CompleteCopyRefused
from backend.core.tables.duckdb import read_datatable_arrow
from backend.models.access.users import User
from backend.models.base import utcnow
from backend.models.modeling.lifecycle import ModelAsset, ModelRun, ModelVersion
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.assets import AssetKind
from backend.modules.modeling.contracts import ModelInputBinding
from backend.modules.modeling.history_admission import available_history
from backend.modules.modeling.snapshot_access import (
    capture_version,
    register_run,
    require_run,
    require_version,
)
from backend.modules.modeling.snapshot_inputs import prepare_run_inputs
from backend.modules.object_storage import get_object_storage, project_storage_scope
from backend.modules.permissions.data_access.contributions import (
    Contribution,
    replace_source_contributions,
)
from backend.modules.permissions.data_access.operation_requirements import set_rule_operations
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.integration.tabular.test_governed_table_reader import access_fixture as access_fixture
from backend.tests.integration.tabular.test_governed_table_reader import iceberg_catalog as iceberg_catalog
from backend.tests.integration.tabular.test_governed_table_reader import native_storage as native_storage
from backend.tests.integration.tabular.test_governed_table_reader import world as world
from backend.tests.integration.apps.test_library_transfer_records import _export
from backend.tests.support.model_runner_fixtures import self_hosted_profile
from backend.workers import access_context

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def storage(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "object_storage_local_root", str(tmp_path))


@contextmanager
def _worker(monkeypatch, world):
    monkeypatch.setattr(access_context, "_worker_pid", os.getpid())
    monkeypatch.setattr(
        "backend.workers.runtime.get_session",
        lambda: Session(world.engine if get_access_principal() else world.owner_engine),
    )
    with principal_scope(None):
        token = access_context._mode.set("system")
        try:
            yield
        finally:
            access_context._mode.reset(token)


@dataclass
class ModelCase:
    model: uuid.UUID
    run: uuid.UUID
    payload: bytes
    user: AuthUser


@contextmanager
def model_case(
    world,
    monkeypatch,
    *,
    register=True,
    prepare=True,
    run_kind="evaluate",
    task_type="video_events",
    input_role="context",
    target_column=None,
    branch_id=None,
    table_id=None,
):
    w = world
    run_id, model_id, profile_id = uuid.uuid4(), None, None
    payload = b"private source row name=b score=10"
    try:
        with Session(w.owner_engine) as owner, project_branch_scope(branch_id):
            project = owner.get(Project, w.f.project)
            actor = owner.get(User, uuid.UUID(w.f.principal.principal_id))
            with project_branch_scope(None):
                profile, _ = self_hosted_profile(owner, project, actor)
            profile_id = profile.id
            model = ModelAsset(
                project_id=project.id,
                project_branch_id=branch_id,
                tenant_id=project.tenant_id,
                name="Captured model",
                task_type=task_type,
                target_column=target_column,
                input_schema={},
                output_schema={},
                training_spec={},
                release_policy={},
                created_by=actor.id,
                updated_by=actor.id,
            )
            owner.add(model)
            owner.flush()
            model_id = model.id
            table = owner.get(DataTable, table_id or w.table_id)
            binding = ModelInputBinding(
                role=input_role,
                kind="datatable",
                table_id=table.id,
                transaction_id=table.live_transaction_id,
            ).model_dump(mode="json")
            manifest = b'{"input": "complete authenticated source rows"}'
            with project_storage_scope(project.tenant_id, project.id):
                storage = get_object_storage()
                storage.put(f"models/runs/{run_id}/input.json", manifest)
                storage.put(f"models/runs/{run_id}/outputs/run.log", payload)
            run = ModelRun(
                id=run_id,
                project_branch_id=branch_id,
                tenant_id=project.tenant_id,
                project_id=project.id,
                model_id=model.id,
                run_kind=run_kind,
                status="queued",
                phase="admitted",
                compute_profile_id=profile.id,
                max_runtime_seconds=600,
                provider="self_hosted",
                input_bindings=[binding],
                run_spec={},
                input_manifest_key=f"models/runs/{run_id}/input.json",
                input_manifest_sha256=hashlib.sha256(manifest).hexdigest(),
                output_prefix=f"models/runs/{run_id}/outputs",
                reserved_cost_microusd=1,
                requested_by=actor.id,
                admitted_at=utcnow(),
            )
            owner.add(run)
            owner.flush()
            if register:
                with (
                    tenant_scope(project.tenant_id),
                    principal_scope(w.f.principal),
                    project_branch_scope(branch_id),
                ):
                    register_run(owner, run)
            owner.commit()
            if prepare:
                run.status, run.phase = "provisioning", "staging_inputs"
                owner.add(run)
                owner.commit()
                with _worker(monkeypatch, w), project_branch_scope(branch_id):
                    prepare_run_inputs(owner, run)
                owner.commit()
                run.status, run.phase = "succeeded", "completed"
                owner.add(run)
                owner.commit()
            user = AuthUser(
                user_id=str(actor.id),
                email=actor.email,
                display_name=actor.display_name,
                tenant_id=project.tenant_id,
            )
        yield ModelCase(model_id, run_id, payload, user)
    finally:
        with w.owner_engine.begin() as cleanup:
            if model_id:
                cleanup.execute(text("DELETE FROM model_assets WHERE id=:id"), {"id": model_id})
            cleanup.execute(
                text("DELETE FROM model_compute_policies WHERE project_id=:p"), {"p": w.f.project}
            )
            if profile_id:
                cleanup.execute(
                    text("DELETE FROM model_compute_profiles WHERE id=:id"), {"id": profile_id}
                )


def test_model_archive_retains_full_rows_and_fails_after_revocation(world, monkeypatch):
    w = world
    w.grant(w.f.first, w.f.second)
    with model_case(w, monkeypatch) as case:
        with w.as_viewer() as reader:
            proof = require_run(reader.session, reader.session.get(ModelRun, case.run))
            assert proof["captured"] is True
            assert {str(w.first), str(w.second)} <= set(proof["read_tuples"])
            project = reader.session.get(Project, w.f.project)
            content, receipt = _export(reader.session, project, case.user, "model", case.model)
            assert case.payload in content.values()
            assert {"kind": "run", "id": str(case.run)} in receipt["model_snapshots"]
            assert {str(w.first), str(w.second)} <= set(receipt["tuple_ids"])
        w.grant()
        with w.as_viewer() as reader:
            assert read_datatable_arrow(reader.session, reader.table).column(
                "name"
            ).to_pylist() == ["j"]
            with pytest.raises(HTTPException) as denied:
                _export(
                    reader.session,
                    reader.session.get(Project, w.f.project),
                    case.user,
                    "model",
                    case.model,
                )
            assert denied.value.status_code == 403


def test_unknown_legacy_output_is_not_certified_from_current_rules(world, monkeypatch):
    world.grant(world.f.first, world.f.second)
    with model_case(world, monkeypatch, register=False, prepare=False) as case:
        with world.as_viewer() as reader:
            with pytest.raises(HTTPException) as denied:
                require_run(reader.session, reader.session.get(ModelRun, case.run))
            assert denied.value.status_code == 409
            assert denied.value.detail["code"] == "model_access_evidence_missing"


def test_complete_input_admission_refuses_a_filtered_training_population(world, monkeypatch):
    world.grant(world.f.first)
    with model_case(world, monkeypatch, prepare=False) as case:
        with Session(world.owner_engine) as owner:
            run = owner.get(ModelRun, case.run)
            run.status, run.phase = "provisioning", "staging_inputs"
            owner.add(run)
            owner.commit()
            with _worker(monkeypatch, world), pytest.raises(CompleteCopyRefused):
                prepare_run_inputs(owner, run)
            assert owner.scalar(
                text(
                    "SELECT captured_at IS NULL FROM lodge_private.model_snapshot_receipts "
                    "WHERE subject_id=:id"
                ),
                {"id": case.run},
            )


def test_removed_export_rule_cannot_declassify_saved_outputs(world, monkeypatch):
    w = world
    key, rule = uuid.uuid4(), uuid.uuid4()
    with Session(w.owner_engine) as owner:
        owner.execute(
            text(
                "INSERT INTO access_keys(id,tenant_id,project_id,dimension_id,value,name) "
                "VALUES(:id,:tenant,:project,:dimension,'model-export','Model export')"
            ),
            {"id": key, "tenant": w.f.tenant, "project": w.f.project, "dimension": w.f.dimension},
        )
        floor = AccessRequirements(frozenset({ScopeRequirement(w.f.dimension, frozenset({key}))}))
        set_rule_operations(
            owner,
            w.f.project,
            AssetKind.DATATABLE,
            w.table_id,
            rule,
            frozenset({"export"}),
            AccessRequirements(),
            {"score": floor},
        )
        owner.commit()
    w.grant(w.f.first, w.f.second)
    with model_case(w, monkeypatch) as case:
        with w.as_viewer() as reader:
            run = reader.session.get(ModelRun, case.run)
            assert require_run(reader.session, run)["captured"]
            with pytest.raises(HTTPException) as denied:
                require_run(reader.session, run, operation="export")
            assert denied.value.status_code == 403
        with Session(w.owner_engine) as owner:
            set_rule_operations(
                owner,
                w.f.project,
                AssetKind.DATATABLE,
                w.table_id,
                rule,
                frozenset(),
                AccessRequirements(),
                {},
            )
            owner.commit()
        with w.as_viewer() as reader:
            run = reader.session.get(ModelRun, case.run)
            assert require_run(reader.session, run)["captured"]
            with pytest.raises(HTTPException) as denied:
                require_run(reader.session, run, operation="export")
            assert denied.value.status_code == 403
        w.grant(w.f.first, w.f.second, key)
        with w.as_viewer() as reader:
            assert require_run(
                reader.session, reader.session.get(ModelRun, case.run), operation="export"
            )["captured"]


def test_trained_version_inherits_run_floor_and_rejects_mutable_run_authority(world, monkeypatch):
    w = world
    w.grant(w.f.first, w.f.second)
    with model_case(w, monkeypatch, run_kind="train") as case:
        with w.as_viewer() as reader:
            run = reader.session.get(ModelRun, case.run)
            version = ModelVersion(
                model_id=case.model,
                project_id=w.f.project,
                tenant_id=w.f.tenant,
                version=1,
                state="candidate",
                runtime_kind="approved_custom",
                source_kind="training_run",
                training_run_id=run.id,
                artifact_key="bundle",
                artifact_sha256="a" * 64,
                artifact_size_bytes=1,
                manifest_key="manifest",
                environment_lock_key="environment",
                environment_lock_sha256="c" * 64,
                manifest_sha256="b" * 64,
                input_schema={},
                output_schema={},
                metrics_summary={},
                training_summary={},
                created_by=run.requested_by,
            )
            reader.session.add(version)
            reader.session.flush()
            capture_version(
                reader.session,
                version,
                sources=[{"asset_kind": "model", "asset_id": str(case.model)}],
            )
            assert require_version(reader.session, version)["input_runs"] == [str(case.run)]
            reader.session.commit()
            identity = version.id
        with Session(w.owner_engine) as owner:
            owner.execute(
                text(
                    "UPDATE model_runs SET run_spec='{}'::jsonb||jsonb_build_object('forged',true) "
                    "WHERE id=:id"
                ),
                {"id": case.run},
            )
            owner.commit()
        with w.as_viewer() as reader:
            with pytest.raises(HTTPException) as denied:
                require_version(reader.session, reader.session.get(ModelVersion, identity))
            assert denied.value.status_code == 403
            # A forged run is never a reader's restriction, so no history omits it.
            assert denied.value.detail["code"] == "model_content_unavailable"
            with pytest.raises(HTTPException) as listed:
                available_history(
                    reader.session,
                    [reader.session.get(ModelVersion, identity)],
                    require_version,
                    Response(),
                    available_only=True,
                )
            assert listed.value.detail["code"] == "model_content_unavailable"
            with pytest.raises(DBAPIError):
                with reader.session.begin_nested():
                    reader.session.execute(
                        text("DELETE FROM lodge_private.model_snapshot_receipts")
                    )


def _listed(session, *ids):
    """The kept run ids and the restricted count of one available-history list."""
    response = Response()
    rows = [session.get(ModelRun, identity) for identity in ids]
    kept = available_history(session, rows, require_run, response, available_only=True)
    return [row.id for row in kept], response.headers["X-Lodge-Restricted-History-Count"]


def _queue_sibling(world, case):
    """A newly admitted run of the same model, which has read no rows yet."""
    f = world.f
    with Session(world.owner_engine) as owner:
        run = owner.get(ModelRun, case.run)
        values = run.model_dump(exclude={"id", "created_at", "updated_at"})
        identity = uuid.uuid4()
        sibling = ModelRun(
            **values
            | {
                "id": identity,
                "status": "queued",
                "phase": "admitted",
                "input_manifest_key": f"models/runs/{identity}/input.json",
                "output_prefix": f"models/runs/{identity}/outputs",
            }
        )
        owner.add(sibling)
        owner.flush()
        with tenant_scope(f.tenant), principal_scope(f.principal):
            register_run(owner, sibling)
        owner.commit()
    return identity


def test_history_omits_only_the_run_whose_original_rows_were_withdrawn(world, monkeypatch):
    w = world
    w.grant(w.f.first, w.f.second)
    with model_case(w, monkeypatch) as case:
        sibling = _queue_sibling(w, case)
        ids = (sibling, case.run, sibling)
        with w.as_viewer() as reader:
            assert _listed(reader.session, *ids) == (list(ids), "0")
        w.grant()
        with w.as_viewer() as reader:
            # The entry after the refusal is still verified in the same session.
            assert _listed(reader.session, *ids) == ([sibling, sibling], "1")
            with pytest.raises(HTTPException) as strict:
                require_run(reader.session, reader.session.get(ModelRun, case.run))
            assert strict.value.status_code == 403
            assert strict.value.detail["code"] == "model_inputs_restricted"


def _restrict(w, kind, target, key):
    """Require a new key to open one asset, after its content was captured."""
    floor = ScopeRequirement(w.f.dimension, frozenset({key}))
    with Session(w.owner_engine) as owner:
        owner.execute(
            text(
                "INSERT INTO access_keys(id,tenant_id,project_id,dimension_id,value,name) "
                "VALUES(:id,:tenant,:project,:dimension,'model-table','Model table')"
            ),
            {
                "id": key,
                "tenant": w.f.tenant,
                "project": w.f.project,
                "dimension": w.f.dimension,
            },
        )
        replace_source_contributions(
            owner,
            w.f.project,
            source_kind="direct",
            source_id=uuid.uuid4(),
            contributions=[Contribution(kind, target, AccessRequirements(frozenset({floor})))],
        )
        owner.commit()


def test_history_omits_a_run_whose_source_table_is_closed_but_never_a_refused_reader(
    world, monkeypatch
):
    w = world
    key = uuid.uuid4()
    w.grant(w.f.first, w.f.second)
    with model_case(w, monkeypatch) as case:
        _restrict(w, AssetKind.DATATABLE, w.table_id, key)
        with w.as_viewer() as reader:
            assert _listed(reader.session, case.run) == ([], "1")
        w.grant(w.f.first, w.f.second, key)
        with w.as_viewer() as reader:
            assert _listed(reader.session, case.run) == ([case.run], "0")
        with Session(w.owner_engine) as owner:
            owner.execute(
                text("UPDATE users SET is_active=false WHERE id=:id"), {"id": case.user.user_id}
            )
            owner.commit()
        try:
            with w.as_viewer() as reader, pytest.raises(HTTPException) as refused:
                _listed(reader.session, case.run)
            assert refused.value.detail["code"] == "model_content_unavailable"
        finally:
            with Session(w.owner_engine) as owner:
                owner.execute(
                    text("UPDATE users SET is_active=true WHERE id=:id"), {"id": case.user.user_id}
                )
                owner.commit()


def test_history_of_a_model_this_reader_cannot_open_is_refused_not_omitted(world, monkeypatch):
    w = world
    w.grant(w.f.first, w.f.second)
    with model_case(w, monkeypatch) as case:
        _restrict(w, AssetKind.MODEL, case.model, uuid.uuid4())
        with w.as_viewer() as reader, pytest.raises(HTTPException) as refused:
            _listed(reader.session, case.run)
        assert refused.value.detail["code"] == "model_content_unavailable"


def test_http_log_rechecks_original_source_floor(world, monkeypatch, client):
    from backend.api.auth import set_auth_provider
    from backend.core.auth.local import LocalAuthProvider
    from backend.core.db import session as sessions

    def factory():
        return Session(world.engine)

    monkeypatch.setattr(sessions, "_session_factory", factory)
    monkeypatch.setattr(sessions, "_control_session_factory", factory)
    set_auth_provider(LocalAuthProvider(session_factory=factory))
    from backend.tests.support.http_fixtures import _token_for

    w = world
    w.grant(w.f.first, w.f.second)
    with model_case(w, monkeypatch) as case:
        with Session(w.owner_engine) as owner:
            run = owner.get(ModelRun, case.run)
            run.provider_state = {
                "runner": {"outputs": {"run.log": {"size_bytes": len(case.payload)}}}
            }
            owner.add(run)
            owner.commit()
            token = _token_for(owner.get(User, uuid.UUID(case.user.user_id)))
        from unittest.mock import Mock

        from backend.api.modeling import run_log_routes

        actual = get_object_storage()
        reads = Mock(wraps=actual.get)
        monkeypatch.setattr(
            run_log_routes,
            "get_object_storage",
            lambda: type("Store", (), {"get": staticmethod(reads)})(),
        )
        headers = {"Authorization": f"Bearer {token}", "X-Tenant-Id": str(w.f.tenant)}
        allowed = client.get(f"/api/model-runs/{case.run}/log", headers=headers)
        assert allowed.status_code == 200, allowed.text
        assert allowed.content == case.payload
        w.grant()
        denied = client.get(f"/api/model-runs/{case.run}/log", headers=headers)
        assert denied.status_code == 403, denied.text
        assert case.payload not in denied.content

        assert reads.call_count == 1, "revocation must block before the owner reads stored content"
        w.grant(w.f.first, w.f.second)

        def withdrawn_during_read(key):
            payload = actual.get(key)
            w.grant()
            return payload

        reads.side_effect = withdrawn_during_read
        revoked = client.get(f"/api/model-runs/{case.run}/log", headers=headers)
        assert revoked.status_code == 403, revoked.text
        assert case.payload not in revoked.content
