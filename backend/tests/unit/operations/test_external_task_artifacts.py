from __future__ import annotations

import io
import json
import tarfile
import uuid
from datetime import datetime, timezone

import pytest
from sqlmodel import Session

from backend.config import settings
from backend.core.files import create_file_asset
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.models.knowledge.site_models import SpatialWorldSnapshot
from backend.models.project_branches import ProjectBranch
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project
from backend.modules.assets.types import AssetKind
from backend.modules.compliance.export_controls import ExportControls, set_export_controls
from backend.modules.object_storage import get_object_storage
from backend.modules.object_storage.factory import _BACKEND_CACHE, _backend_config_key
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.operations.external_task_artifacts import (
    enforce_input_artifact_policy,
    parse_input_artifact_bindings,
    resolve_input_artifacts,
    upload_input_artifacts,
)
from backend.modules.ontology.operations.external_task_world_assets import upload_world_assets
from backend.modules.ontology.operations.external_task_world_inputs import (
    enforce_world_snapshot_policy,
    upload_world_snapshot,
)
from backend.modules.ontology.spatial.snapshot_integrity import (
    serialize_spatial_world_snapshot,
    spatial_world_snapshot_hash,
)
from backend.modules.permissions.data_access.property_values import set_rule_properties
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.modules.permissions.role_lookup import role_id_for_key
from backend.tests.support.acting_person import join_organization
from backend.tests.support.guest_access import define_dimension, grant_principal, owner_role


@pytest.fixture(autouse=True)
def _local_object_storage(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    monkeypatch.setitem(
        _BACKEND_CACHE, _backend_config_key(settings), LocalFilesystemBackend(tmp_path)
    )


def _run(project: Project, *, branch_id: uuid.UUID | None, file_id: uuid.UUID):
    return OntologyOperationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        project_branch_id=branch_id,
        operation_type_id=uuid.uuid4(),
        target_entity_id=uuid.uuid4(),
        parameters={"evidence_file_id": str(file_id)},
    )


def _config() -> dict[str, object]:
    return {
        "input_artifacts": [
            {
                "name": "evidence.zip",
                "parameter": "evidence_file_id",
                "content_types": ["application/zip"],
            }
        ]
    }


def test_input_artifact_bindings_reject_aliases_and_unsafe_names() -> None:
    with pytest.raises(OperationValidationError, match="must be unique"):
        parse_input_artifact_bindings(
            {
                "input_artifacts": [
                    {"name": "first", "parameter": "file_id"},
                    {"name": "second", "parameter": "file_id"},
                ]
            }
        )
    with pytest.raises(OperationValidationError, match="invalid name"):
        parse_input_artifact_bindings(
            {"input_artifacts": [{"name": "../evidence", "parameter": "file_id"}]}
        )
    with pytest.raises(OperationValidationError, match="is reserved"):
        parse_input_artifact_bindings(
            {"input_artifacts": [{"name": "world_snapshot.json", "parameter": "file_id"}]}
        )
    with pytest.raises(OperationValidationError, match="is reserved"):
        parse_input_artifact_bindings(
            {"input_artifacts": [{"name": "world_assets.tar", "parameter": "file_id"}]}
        )
    with pytest.raises(OperationValidationError, match="content_types"):
        parse_input_artifact_bindings(
            {
                "input_artifacts": [
                    {
                        "name": "evidence",
                        "parameter": "file_id",
                        "content_types": ["application/zip\r\nX-Injected: yes"],
                    }
                ]
            }
        )


def test_input_artifacts_follow_branch_overlay_without_sibling_leakage(
    db_session: Session,
    project: Project,
) -> None:
    main_file = create_file_asset(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        created_by=None,
        data=b"main evidence",
        filename="evidence.zip",
        content_type="application/zip",
    )
    first_branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="First artifact branch",
        clock_at=datetime.now(timezone.utc),
        status="active",
    )
    second_branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Second artifact branch",
        clock_at=datetime.now(timezone.utc),
        status="active",
    )
    db_session.add(first_branch)
    db_session.add(second_branch)
    db_session.commit()

    with selected_branch_scope(first_branch.id):
        first_branch_file = create_file_asset(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            created_by=None,
            data=b"branch evidence",
            filename="evidence.zip",
            content_type="application/zip",
        )
    with selected_branch_scope(second_branch.id):
        inherited = resolve_input_artifacts(
            db_session,
            run=_run(project, branch_id=second_branch.id, file_id=main_file.id),
            config=_config(),
            max_input_bytes=1024,
        )
        with pytest.raises(OperationValidationError, match="outside the operation scope"):
            resolve_input_artifacts(
                db_session,
                run=_run(
                    project,
                    branch_id=second_branch.id,
                    file_id=first_branch_file.id,
                ),
                config=_config(),
                max_input_bytes=1024,
            )

    assert len(inherited) == 1
    assert inherited[0].file.id == main_file.id
    assert inherited[0].name == "evidence.zip"


def test_input_artifact_transfer_enforces_project_policy(
    db_session: Session,
    project: Project,
) -> None:
    file = create_file_asset(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        created_by=None,
        data=b"controlled evidence",
        filename="evidence.zip",
        content_type="application/zip",
    )
    set_export_controls(db_session, project.id, ExportControls(classification="ITAR"))
    run = _run(project, branch_id=None, file_id=file.id)
    run.executed_by = uuid.uuid4()
    artifacts = resolve_input_artifacts(
        db_session,
        run=run,
        config=_config(),
        max_input_bytes=1024,
    )

    with pytest.raises(OperationValidationError, match="project policy blocked"):
        enforce_input_artifact_policy(db_session, run=run, artifacts=artifacts)


@pytest.mark.parametrize("restricted_collection", ["entities", "relationships"])
def test_world_snapshot_transfer_rejects_data_restricted_from_authorizing_user(
    db_session: Session,
    project: Project,
    normal_user: User,
    monkeypatch: pytest.MonkeyPatch,
    restricted_collection: str,
) -> None:
    join_organization(db_session, normal_user, project.tenant_id)
    db_session.add(
        ProjectMember(
            project_id=project.id,
            user_id=normal_user.id,
            role_id=role_id_for_key(db_session, key="viewer", tenant_id=project.tenant_id),
            added_by=project.owner_id,
        )
    )
    run = _run(project, branch_id=None, file_id=uuid.uuid4())
    run.executed_by = normal_user.id
    source = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="site_object",
        canonical_name="Dock",
    )
    target = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="site_object",
        canonical_name="Vault",
        properties={"secret": "restricted"},
    )
    db_session.add_all([source, target])
    db_session.flush()
    edge = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=source.id,
        to_entity_id=target.id,
        relationship_type="adjacent_to",
        properties={"secret": "restricted"},
    )
    db_session.add(edge)
    db_session.flush()
    defined = define_dimension(db_session, project, "site", ["secure"])
    requirement = AccessRequirements(
        frozenset({ScopeRequirement(defined.dimension, frozenset({defined.keys["secure"]}))})
    )
    # Canonical restrictions: the frozen copy carries the protected value, the
    # live record keeps it in the policed protected store.
    kind = AssetKind.ENTITY if restricted_collection == "entities" else AssetKind.RELATIONSHIP
    with owner_role(db_session):
        set_rule_properties(
            db_session,
            project.id,
            kind,
            target.id if kind == AssetKind.ENTITY else edge.id,
            uuid.uuid4(),
            {"secret": requirement},
        )
    payload: dict[str, object] = {
        "entities": [{"id": str(source.id)}, {"id": str(target.id)}],
        "relationships": [{"id": str(edge.id)}],
    }
    snapshot = SpatialWorldSnapshot(
        tenant_id=project.tenant_id,
        project_id=project.id,
        site_model_id=uuid.uuid4(),
        schema_version=2,
        content_hash="a" * 64,
        entity_count=2,
        relationship_count=1,
        snapshot=payload,
    )
    monkeypatch.setattr(
        "backend.modules.ontology.operations.external_task_world_inputs.enforce_project_policy",
        lambda *args, **kwargs: None,
    )
    reader = AccessPrincipal("user", str(normal_user.id))

    with tenant_scope(project.tenant_id), principal_scope(reader):
        with pytest.raises(OperationValidationError, match="restricted ontology data"):
            enforce_world_snapshot_policy(db_session, run=run, snapshot=snapshot)

    grant_principal(db_session, defined, reader, "secure")
    with tenant_scope(project.tenant_id), principal_scope(reader):
        enforce_world_snapshot_policy(db_session, run=run, snapshot=snapshot)


def test_input_artifact_transfer_checks_cancellation_between_storage_chunks(
    db_session: Session,
    project: Project,
) -> None:
    file = create_file_asset(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        created_by=None,
        data=b"eightbit",
        filename="evidence.zip",
        content_type="application/zip",
    )
    artifacts = resolve_input_artifacts(
        db_session,
        run=_run(project, branch_id=None, file_id=file.id),
        config=_config(),
        max_input_bytes=1024,
    )

    class ChunkedStorage:
        @staticmethod
        def download_to(_key, destination) -> int:
            destination.write(b"four")
            destination.write(b"bits")
            return 8

    class RejectingClient:
        @staticmethod
        def upload_input(**_kwargs) -> None:
            raise AssertionError("cancelled input must not reach the external endpoint")

    checks = 0

    def cancel_between_chunks() -> None:
        nonlocal checks
        checks += 1
        if checks == 3:
            raise RuntimeError("cancelled")

    with pytest.raises(RuntimeError, match="cancelled"):
        upload_input_artifacts(
            RejectingClient(),  # type: ignore[arg-type]
            task_id=str(uuid.uuid4()),
            artifacts=artifacts,
            object_storage=ChunkedStorage(),  # type: ignore[arg-type]
            cancel_check=cancel_between_chunks,
        )


def test_world_snapshot_transfer_uses_complete_canonical_hashed_bytes() -> None:
    snapshot_id = uuid.uuid4()
    project_id = uuid.uuid4()
    site_model_id = uuid.uuid4()
    captured_at = datetime.now(timezone.utc)
    payload = {
        "schema_version": 2,
        "captured_at": captured_at.isoformat(),
        "captured_by": None,
        "source_operation_run_id": None,
        "label": "Frozen task world",
        "tenant_id": None,
        "project_id": str(project_id),
        "project_branch_id": None,
        "site_model": {"id": str(site_model_id)},
        "entities": [{"id": str(uuid.uuid4()), "properties": {"complete": "value"}}],
        "relationships": [],
    }
    snapshot = SpatialWorldSnapshot(
        id=snapshot_id,
        project_id=project_id,
        site_model_id=site_model_id,
        captured_at=captured_at,
        label="Frozen task world",
        schema_version=2,
        content_hash=spatial_world_snapshot_hash(payload),
        entity_count=1,
        relationship_count=0,
        snapshot=payload,
    )

    class RecordingClient:
        artifact: dict | None = None
        content = b""

        @classmethod
        def upload_input(cls, *, artifact, source, **_kwargs) -> None:
            cls.artifact = artifact
            cls.content = b"".join(source)

    declaration = upload_world_snapshot(
        RecordingClient(),  # type: ignore[arg-type]
        task_id=str(uuid.uuid4()),
        snapshot=snapshot,
        max_input_bytes=1024 * 1024,
    )

    assert RecordingClient.content == serialize_spatial_world_snapshot(payload)
    assert declaration == RecordingClient.artifact
    assert declaration["source_kind"] == "spatial_world_snapshot"
    assert declaration["source_id"] == str(snapshot.id)
    assert declaration["sha256"] == snapshot.content_hash


def test_world_assets_transfer_contains_attested_site_source(
    db_session: Session,
    project: Project,
    admin_user,
) -> None:
    source_bytes = b"complete source scene"
    source = create_file_asset(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        created_by=admin_user.id,
        data=source_bytes,
        filename="room.glb",
        content_type="model/gltf-binary",
    )
    geometry_bytes = b"shared entity geometry"
    geometry_source = create_file_asset(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        created_by=admin_user.id,
        data=geometry_bytes,
        filename="fixture.glb",
        content_type="model/gltf-binary",
    )
    site_model_id = uuid.uuid4()
    bindings = [uuid.uuid4(), uuid.uuid4()]
    storage = get_object_storage()
    for binding_id in bindings:
        storage.put(
            f"site-models/{site_model_id}/entity-geometries/{binding_id}.glb",
            geometry_bytes,
            content_type="model/gltf-binary",
        )
    snapshot = SpatialWorldSnapshot(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        site_model_id=site_model_id,
        schema_version=2,
        content_hash="b" * 64,
        entity_count=2,
        relationship_count=0,
        snapshot={
            "site_model": {
                "id": str(site_model_id),
                "source_format": "glb",
                "source_file": {
                    "id": str(source.id),
                    "content_hash": source.content_hash,
                    "content_type": source.content_type,
                    "size_bytes": source.size_bytes,
                },
            },
            "entities": [
                {
                    "id": str(uuid.uuid4()),
                    "geometry": {
                        "kind": "glb",
                        "binding_id": str(binding_id),
                        "source_file_id": str(geometry_source.id),
                        "source_content_hash": geometry_source.content_hash,
                        "storage_path": f"entity-geometries/{binding_id}.glb",
                    },
                }
                for binding_id in bindings
            ],
            "relationships": [],
        },
    )
    run = _run(project, branch_id=None, file_id=uuid.uuid4())
    run.executed_by = admin_user.id

    class RecordingClient:
        content = b""

        @classmethod
        def upload_input(cls, *, source, **_kwargs) -> None:
            cls.content = b"".join(source)

    declaration = upload_world_assets(
        db_session,
        RecordingClient(),  # type: ignore[arg-type]
        run=run,
        task_id=str(run.id),
        snapshot=snapshot,
        max_input_bytes=1024 * 1024,
        other_input_bytes=0,
    )

    with tarfile.open(fileobj=io.BytesIO(RecordingClient.content), mode="r:") as archive:
        geometry_path = f"entity_geometry/{geometry_source.content_hash}.glb"
        assert archive.getnames() == ["manifest.json", geometry_path, "site_model/source.glb"]
        manifest_file = archive.extractfile("manifest.json")
        source_file = archive.extractfile("site_model/source.glb")
        geometry_file = archive.extractfile(geometry_path)
        assert manifest_file is not None
        assert source_file is not None
        assert geometry_file is not None
        manifest = json.loads(manifest_file.read())
        assert source_file.read() == source_bytes
        assert geometry_file.read() == geometry_bytes
    assert manifest["world_snapshot_id"] == str(snapshot.id)
    assert manifest["world_snapshot_hash"] == snapshot.content_hash
    assert manifest["site_model"]["sha256"] == source.content_hash
    assert len(manifest["entity_geometries"]) == 2
    assert {item["path"] for item in manifest["entity_geometries"]} == {geometry_path}
    assert declaration["source_kind"] == "spatial_world_assets"
    assert declaration["source_id"] == str(snapshot.id)
