"""Model copies retain an independent complete draft and its immutable binary base."""

from __future__ import annotations

import hashlib
import io
import tarfile
import uuid
import zipfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from dataclasses import replace

import pytest
from fastapi import HTTPException
from sqlalchemy import text
from sqlmodel import Session, select

from backend.core.auth.base import AuthUser
from backend.core.middleware.library_context import library_folder_scope
from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.file_asset import FileAsset
from backend.models.modeling.lifecycle import ModelAsset, ModelVersion
from backend.modules.assets import AssetKind
from backend.modules.library import operations
from backend.modules.library.transfers import archive_io, blob_stream, copy_model
from backend.modules.library.transfers.archive_content import export_entry
from backend.modules.library.transfers.archive_io import ArchiveWriter
from backend.modules.library.transfers.control import PlannedEntry, TransferCancelled
from backend.modules.library.transfers.copy_configuration import clone_configuration
from backend.modules.modeling import artifact_versions, bundle_staging, source_draft
from backend.modules.modeling.artifact_versions import BundleSource, register_bundle_version
from backend.modules.modeling.errors import ModelAdmissionError
from backend.modules.modeling.source_bundle import build_archive, seed_from_version
from backend.modules.modeling.source_draft import load_tree, save_tree
from backend.modules.modeling.source_template import FILES
from backend.modules.object_storage import transaction_writes
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.tests.support.data_access import access_fixture as access_fixture


@pytest.fixture
def model_copy_fixture(access_fixture, owner_engine):
    yield access_fixture
    with owner_engine.begin() as connection:
        connection.execute(
            text("DELETE FROM asset_edges WHERE created_by=:actor"),
            {"actor": access_fixture.principal.principal_id},
        )


def _archive(fmt):
    output = io.BytesIO()
    members = {**FILES, "weights.bin": b"\x00\xff\x81" * 1_000_000}
    if fmt == "zip":
        with zipfile.ZipFile(output, "w") as archive:
            for name, value in members.items():
                archive.writestr(name, value)
    else:
        with tarfile.open(fileobj=output, mode="w:gz") as archive:
            for name, value in members.items():
                data = value.encode() if isinstance(value, str) else value
                info = tarfile.TarInfo(name)
                info.size = len(data)
                archive.addfile(info, io.BytesIO(data))
    return output.getvalue()


@pytest.mark.parametrize("fmt", [None, "zip", "tar.gz"])
@pytest.mark.parametrize("outcome", ["commit", "cancel", "corrupt", "upload_failure"])
def test_full_model_source_copy_and_transaction_compensation(
    engine, owner_engine, model_copy_fixture, monkeypatch, tmp_path, fmt, outcome
):
    f = model_copy_fixture
    actor = uuid.UUID(f.principal.principal_id)
    user = AuthUser(user_id=str(actor), email="reader@example.test", display_name="Reader")
    storage = LocalFilesystemBackend(tmp_path)
    for module in (
        archive_io,
        blob_stream,
        copy_model,
        artifact_versions,
        bundle_staging,
        source_draft,
        transaction_writes,
    ):
        monkeypatch.setattr(module, "get_object_storage", lambda: storage)
    # seed/build use the same ordinary storage import independently.
    from backend.modules.modeling import source_bundle

    monkeypatch.setattr(source_bundle, "get_object_storage", lambda: storage)
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(owner_engine) as owner:
        root = operations.project_root(owner, f.project)
        source = ModelAsset(
            project_id=f.project,
            tenant_id=f.tenant,
            name="Complete model",
            task_type="video_events",
            input_schema={},
            output_schema={},
            training_spec={},
            release_policy={},
            created_by=actor,
            updated_by=actor,
        )
        owner.add(source)
        owner.flush()
        base = None
        if fmt:
            payload = _archive(fmt)
            file = FileAsset(
                project_id=f.project,
                tenant_id=f.tenant,
                name="Reviewed code bundle",
                filename="base." + fmt,
                content_type="application/octet-stream",
                size_bytes=len(payload),
                blob_key="reviewed-model-source",
                content_hash=hashlib.sha256(payload).hexdigest(),
                created_by=actor,
            )
            owner.add(file)
            owner.flush()
            base = register_bundle_version(
                owner,
                model=source,
                source=BundleSource(
                    filename="base." + fmt,
                    size_bytes=len(payload),
                    write_to=lambda output: output.write(payload),
                    origin={"source_file_id": str(file.id)},
                ),
                actor_id=actor,
            )
            tree = seed_from_version(source, base, lambda _done: None)
            del tree.files["evaluate.py"]
        else:
            tree = source_bundle.seed_from_template()
        tree.files["predict.py"] = "# Complete editable source 文\n" * 10000
        save_tree(owner, source, tree)
        owner.commit()
        source_id = source.id
        original_base_id = base.id if base else None
        original_base_key = base.artifact_key if base else None
        original_manifest_key = base.manifest_key if base else None
        if outcome == "corrupt":
            key = original_base_key or source_draft.source_key(source_id, 1)
            original = storage.get(key)
            storage.put(key, bytes([original[0] ^ 1]) + original[1:])
    original_keys = set(storage.list())
    put = storage.put
    writes = []

    def cloud_put(key, data, **kwargs):
        writes.append(key)
        with ThreadPoolExecutor(max_workers=1) as provider:
            result = provider.submit(put, key, data, **kwargs).result()
        if outcome == "upload_failure":
            raise IOError("Provider failed after storing bytes")
        return replace(result, size=-1)

    monkeypatch.setattr(storage, "put", cloud_put)

    def checkpoint():
        if outcome == "cancel" and writes:
            raise TransferCancelled()

    with tenant_scope(f.tenant), principal_scope(f.principal), library_folder_scope(root):
        with Session(engine) as session:
            try:
                if outcome in {"commit", "corrupt"}:
                    exported = io.BytesIO()
                    expected = (
                        pytest.raises((ModelAdmissionError, IOError, HTTPException))
                        if outcome == "corrupt"
                        else nullcontext()
                    )
                    with expected, zipfile.ZipFile(exported, "w") as archive:
                        export_entry(
                            session,
                            f.project,
                            user,
                            PlannedEntry(0, "model", source_id, None, None, source.name, "Model"),
                            ArchiveWriter(archive, checkpoint),
                        )
                if outcome == "commit":
                    with zipfile.ZipFile(exported) as archive:
                        assert archive.read("Model/source.json") == storage.get(
                            source_draft.source_key(source_id, 1)
                        )
                        if fmt:
                            assert archive.read("Model/source-base-bundle") == payload
                            assert archive.read("Model/source-base-manifest.json") == storage.get(
                                original_manifest_key
                            )
                target, _ = clone_configuration(
                    session,
                    f.project,
                    source_id,
                    AssetKind.MODEL,
                    user,
                    uuid.uuid4(),
                    checkpoint,
                )
                if outcome != "commit":
                    pytest.fail("An interrupted or corrupt source copy must fail")
                copied = load_tree(target)
                assert copied and copied.revision == 1 and copied.files == tree.files
                assert copied.base_entries == tree.base_entries
                assert target.id != source_id
                if fmt:
                    version = session.get(ModelVersion, copied.base_version_id)
                    assert version and version.id != original_base_id
                    assert version.model_id == target.id and version.state == "candidate"
                    assert version.source_kind == "uploaded_artifact"
                    assert (
                        version.training_run_id
                        is version.approved_at
                        is version.approved_by
                        is None
                    )
                    assert version.artifact_key != original_base_key
                    assert storage.get(version.artifact_key) == payload
                    archive, copied_fmt = build_archive(target, copied, version, lambda _done: None)
                    with archive:
                        if copied_fmt == "zip":
                            with zipfile.ZipFile(archive) as built:
                                assert built.read("weights.bin") == b"\x00\xff\x81" * 1_000_000
                                assert "evaluate.py" not in built.namelist()
                        else:
                            with tarfile.open(fileobj=archive, mode="r:gz") as built:
                                assert (
                                    built.extractfile("weights.bin").read()
                                    == b"\x00\xff\x81" * 1_000_000
                                )
                                assert "evaluate.py" not in built.getnames()
                else:
                    assert copied.base_version_id is None
                    assert not list(
                        session.exec(select(ModelVersion).where(ModelVersion.model_id == target.id))
                    )
                session.commit()
                if fmt:
                    committed_keys = set(storage.list())
                    with pytest.raises(ModelAdmissionError) as duplicate:
                        register_bundle_version(
                            session,
                            model=target,
                            actor_id=actor,
                            source=BundleSource(
                                filename="base." + fmt,
                                size_bytes=len(payload),
                                write_to=lambda output: output.write(payload),
                                origin={"source": "duplicate"},
                            ),
                        )
                    assert duplicate.value.code == "bundle_already_registered"
                    session.rollback()
                    assert set(storage.list()) == committed_keys
                    assert storage.get(version.artifact_key) == payload
            except (TransferCancelled, ModelAdmissionError, IOError) as exc:
                session.rollback()
                if outcome == "commit":
                    raise
                if outcome == "cancel":
                    assert isinstance(exc, TransferCancelled)
                assert set(storage.list()) == original_keys
                assert (
                    len(
                        list(
                            session.exec(
                                select(ModelAsset).where(ModelAsset.project_id == f.project)
                            )
                        )
                    )
                    == 1
                )
    assert original_keys <= set(storage.list())
