from __future__ import annotations

import hashlib
import uuid
from types import SimpleNamespace

import pytest
from sqlmodel import Session

from backend.config import settings
from backend.core.files import create_verified_stream_file_asset
from backend.models.file_asset import FileAsset
from backend.models.projects.projects import Project
from backend.modules.object_storage import get_object_storage
from backend.modules.object_storage.factory import _BACKEND_CACHE, _backend_config_key
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.operations.external_task_outputs import (
    materialize_output_artifacts,
    parse_output_artifacts,
)


@pytest.fixture(autouse=True)
def _local_object_storage(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    monkeypatch.setitem(
        _BACKEND_CACHE, _backend_config_key(settings), LocalFilesystemBackend(tmp_path)
    )


def _declaration() -> dict[str, object]:
    return {
        "name": "reconstruction.json",
        "path": "outputs/reconstruction.json",
        "filename": "reconstruction.json",
        "content_type": "application/json",
        "size_bytes": 128,
        "sha256": "a" * 64,
    }


def test_output_artifacts_require_exact_safe_declarations() -> None:
    assert parse_output_artifacts({"output_artifacts": [_declaration()]}, max_output_bytes=128) == [
        _declaration()
    ]

    traversal = _declaration()
    traversal["path"] = "../reconstruction.json"
    with pytest.raises(OperationValidationError, match="path is invalid"):
        parse_output_artifacts({"output_artifacts": [traversal]}, max_output_bytes=128)

    injected = _declaration()
    injected["content_type"] = "application/json\r\nX-Injected: yes"
    with pytest.raises(OperationValidationError, match="content type is invalid"):
        parse_output_artifacts({"output_artifacts": [injected]}, max_output_bytes=128)


def test_output_artifacts_enforce_distinct_names_and_total_limit() -> None:
    with pytest.raises(OperationValidationError, match="names are invalid"):
        parse_output_artifacts(
            {"output_artifacts": [_declaration(), _declaration()]},
            max_output_bytes=1024,
        )
    with pytest.raises(OperationValidationError, match="endpoint limit"):
        parse_output_artifacts(
            {"output_artifacts": [_declaration()]},
            max_output_bytes=127,
        )


def test_multi_output_failure_removes_flushed_files_and_blobs(
    db_session: Session,
    project: Project,
    admin_user,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    contents = {
        "first.json": b'{"result":"first"}',
        "second.json": b'{"result":"second"}',
    }
    declarations = [
        {
            "name": name,
            "path": f"outputs/{name}",
            "filename": name,
            "content_type": "application/json",
            "size_bytes": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
        }
        for name, data in contents.items()
    ]

    class Client:
        def download_output(self, *, task_id, artifact, destination, cancel_check) -> None:
            assert task_id
            cancel_check()
            destination.write(contents[artifact["name"]])

    created: list[FileAsset] = []

    def persist(session: Session, **kwargs) -> FileAsset:
        if created:
            raise RuntimeError("second output persistence failed")
        file = create_verified_stream_file_asset(session, **kwargs)
        created.append(file)
        return file

    monkeypatch.setattr(
        "backend.modules.ontology.operations.external_task_outputs.enforce_project_policy",
        lambda *_args, **_kwargs: None,
    )
    monkeypatch.setattr(
        "backend.modules.ontology.operations.external_task_outputs.create_verified_stream_file_asset",
        persist,
    )
    run = SimpleNamespace(
        id=uuid.uuid4(),
        project_id=project.id,
        tenant_id=project.tenant_id,
        approved_by=None,
        executed_by=admin_user.id,
        proposed_by=admin_user.id,
    )

    with pytest.raises(RuntimeError, match="second output persistence failed"):
        materialize_output_artifacts(
            db_session,
            client=Client(),  # type: ignore[arg-type]
            task_id=str(run.id),
            run=run,  # type: ignore[arg-type]
            declarations=declarations,
            cancel_check=lambda: None,
        )

    assert len(created) == 1
    assert db_session.get(FileAsset, created[0].id) is None
    assert not get_object_storage().exists(created[0].blob_key)
