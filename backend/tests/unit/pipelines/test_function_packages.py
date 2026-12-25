from __future__ import annotations

import contextlib
import json
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.modules.managed_pipelines import function_packages
from backend.modules.object_storage import ObjectNotFoundError


class _Storage:
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}

    def get(self, key: str) -> bytes:
        if key not in self.objects:
            raise ObjectNotFoundError(key)
        return self.objects[key]

    def put(self, key, data, *, content_type=None):
        self.objects[key] = data if isinstance(data, bytes) else data.read()

    def download_to(self, key, destination):
        destination.write(self.get(key))

    def delete(self, key):
        self.objects.pop(key, None)


def test_function_environment_is_reused_and_rejects_tampered_artifacts(monkeypatch, tmp_path: Path):
    storage = _Storage()
    monkeypatch.setattr(function_packages, "get_object_storage", lambda: storage)
    monkeypatch.setattr(
        function_packages, "project_storage_scope", lambda *args: contextlib.nullcontext()
    )
    builds: list[list[str]] = []

    def prepare(requirements, *, target, cancel_event):
        builds.append(requirements)
        package = target / "sklearn"
        package.mkdir(parents=True)
        (package / "__init__.py").write_text("value = 42\n")
        return "scikit-learn==1.0 --hash=sha256:" + "a" * 64

    monkeypatch.setattr(function_packages, "prepare_environment", prepare)
    session = SimpleNamespace(
        get_bind=lambda: SimpleNamespace(dialect=SimpleNamespace(name="sqlite"))
    )
    project = SimpleNamespace(id=uuid.uuid4(), tenant_id=uuid.uuid4())
    function = SimpleNamespace(id=uuid.uuid4(), package_requirements=["scikit-learn"])

    first = function_packages.stage_function_environment(
        session, project, function, tmp_path / "one"
    )
    second = function_packages.stage_function_environment(
        session, project, function, tmp_path / "two"
    )
    assert len(builds) == 1
    assert first["sha256"] == second["sha256"]
    assert second["import_roots"] == ["sklearn"]
    assert (
        tmp_path / "two" / "site-packages" / "sklearn" / "__init__.py"
    ).read_text() == "value = 42\n"

    storage.objects[first["archive_key"]] += b"tampered"
    with pytest.raises(ValueError, match="integrity check"):
        function_packages.stage_function_environment(session, project, function, tmp_path / "three")


def test_operation_package_preparation_observes_cancellation(monkeypatch):
    from backend.modules.ontology.operations import function_cancellation as cancellation

    session = SimpleNamespace(exec=lambda _query: SimpleNamespace(first=lambda: object()))
    monkeypatch.setattr(cancellation, "get_session", lambda: contextlib.nullcontext(session))
    with cancellation.watch_operation_cancellation(uuid.uuid4()) as cancelled:
        assert cancelled.wait(2)


@pytest.mark.parametrize("published", [None, "same", "same_key", "other_key"])
def test_failed_manifest_publication_preserves_referenced_archive(monkeypatch, tmp_path, published):
    storage = _Storage()
    monkeypatch.setattr(function_packages, "get_object_storage", lambda: storage)
    monkeypatch.setattr(
        function_packages, "project_storage_scope", lambda *args: contextlib.nullcontext()
    )
    metadata = {"archive_key": "new-archive", "requirements": ["scikit-learn"]}
    storage.objects["new-archive"] = b"archive"
    monkeypatch.setattr(function_packages, "_create_environment", lambda *args, **kwargs: metadata)

    def fail_manifest(key, data, *, content_type=None):
        if published is not None:
            value = dict(metadata)
            if published == "same_key":
                value["other"] = "changed"
            elif published == "other_key":
                value["archive_key"] = "different-archive"
            storage.objects[key] = json.dumps(value).encode()
        raise OSError("manifest write timed out")

    monkeypatch.setattr(storage, "put", fail_manifest)
    session = SimpleNamespace(
        get_bind=lambda: SimpleNamespace(dialect=SimpleNamespace(name="sqlite"))
    )
    project = SimpleNamespace(id=uuid.uuid4(), tenant_id=uuid.uuid4())
    function = SimpleNamespace(id=uuid.uuid4(), package_requirements=["scikit-learn"])
    with pytest.raises(OSError, match="manifest write timed out"):
        function_packages.stage_function_environment(session, project, function, tmp_path / "env")
    assert "new-archive" in storage.objects
