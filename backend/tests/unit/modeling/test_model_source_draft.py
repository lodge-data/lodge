"""The editable source's path rules, overlay contents, and bundle packing."""

from __future__ import annotations

import io
import tarfile
import uuid
import zipfile
from types import SimpleNamespace
from typing import Any

import pytest

from backend.modules.modeling.bundle_archive import BundleManifest
from backend.modules.modeling.errors import ModelAdmissionError
from backend.modules.modeling.source_bundle import build_archive, rebased, seed_from_template
from backend.modules.modeling.source_draft import (
    MAX_FILE_BYTES,
    BaseEntry,
    SourceTree,
    check_content,
    check_tree,
    clean_path,
)
from backend.modules.modeling.source_template import FILES


@pytest.mark.parametrize(
    "path",
    [
        "../escape.py",
        "/etc/passwd",
        "a/../b.py",
        "a b.py",
        "a\\b.py",
        "a//b.py",
        "",
        "x/",
        "./a.py",
    ],
)
def test_unsafe_paths_are_refused(path: str) -> None:
    with pytest.raises(ModelAdmissionError) as raised:
        clean_path(path)
    assert raised.value.code == "source_path_invalid"


@pytest.mark.parametrize("path", ["predict.py", "pkg/util.py", "weights/model-v2.json", ".env"])
def test_ordinary_paths_pass_unchanged(path: str) -> None:
    assert clean_path(path) == path


def test_content_limits() -> None:
    check_content("a.py", "x" * MAX_FILE_BYTES)
    with pytest.raises(ModelAdmissionError, match="holds files up to"):
        check_content("a.py", "x" * (MAX_FILE_BYTES + 1))
    with pytest.raises(ModelAdmissionError, match="binary"):
        check_content("a.py", "a\x00b")
    # Size is bytes, not characters.
    with pytest.raises(ModelAdmissionError):
        check_content("a.py", "é" * (MAX_FILE_BYTES // 2 + 1))


def test_a_draft_is_bounded_in_files_and_bytes() -> None:
    check_tree(SourceTree(revision=1, base_version_id=None, files={"a.py": "x"}))
    many = {f"f{i}.py": "x" for i in range(501)}
    with pytest.raises(ModelAdmissionError, match="at most"):
        check_tree(SourceTree(revision=1, base_version_id=None, files=many))
    big = {f"f{i}.txt": "x" * MAX_FILE_BYTES for i in range(17)}
    with pytest.raises(ModelAdmissionError, match="The limit is"):
        check_tree(SourceTree(revision=1, base_version_id=None, files=big))


def test_deleted_paths_are_editable_base_files_the_draft_dropped() -> None:
    tree = SourceTree(
        revision=2,
        base_version_id=None,
        base_entries=[
            BaseEntry("keep.py", 3, True),
            BaseEntry("gone.py", 3, True),
            BaseEntry("weights.bin", 9, False),
        ],
        files={"keep.py": "x", "new.py": "y"},
    )

    assert tree.deleted_paths == ["gone.py"]


def test_the_template_is_a_valid_bundle_that_offers_evaluation() -> None:
    manifest = BundleManifest.model_validate_json(FILES["lodge-model.json"])
    assert manifest.run_kinds == ["batch_predict", "evaluate"]
    assert "MODEL_CARD.md" in FILES
    for path, content in FILES.items():
        assert clean_path(path) == path
        check_content(path, content)
        if path.endswith(".py"):
            compile(content, path, "exec")
    assert seed_from_template().files == FILES


def _version(fmt: str) -> Any:
    return SimpleNamespace(training_summary={"bundle": {"format": fmt}}, artifact_key="k")


def _model() -> Any:
    return SimpleNamespace(tenant_id=uuid.uuid4(), project_id=uuid.uuid4())


def _no_progress(_done: int) -> None:
    return None


def _serve_base(monkeypatch: pytest.MonkeyPatch, base: bytes) -> None:
    """Stand in for the storage read: the base bundle, streamed from memory."""

    monkeypatch.setattr(
        "backend.modules.modeling.source_bundle._open_base",
        lambda model, version, progress: io.BytesIO(base),
    )


def test_a_template_draft_packs_into_a_zip_with_every_file(monkeypatch: pytest.MonkeyPatch) -> None:
    archive, fmt = build_archive(_model(), seed_from_template(), None, _no_progress)
    with archive:
        assert fmt == "zip"
        assert set(zipfile.ZipFile(archive).namelist()) == set(FILES)


def _base_tar() -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        for name, data, mode in (
            ("lodge-model.json", b"{}", 0o644),
            ("run.sh", b"echo old\n", 0o755),
            ("dropped.py", b"old", 0o644),
            ("weights.bin", bytes(range(256)) * 4, 0o644),
        ):
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = mode
            tar.addfile(info, io.BytesIO(data))
        link = tarfile.TarInfo("alias.bin")
        link.type = tarfile.SYMTYPE
        link.linkname = "weights.bin"
        tar.addfile(link)
    return buffer.getvalue()


def test_a_draft_over_a_tar_base_keeps_untouched_entries_and_modes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    base = _base_tar()
    _serve_base(monkeypatch, base)
    tree = SourceTree(
        revision=3,
        base_version_id=None,
        base_entries=[
            BaseEntry("lodge-model.json", 2, True),
            BaseEntry("run.sh", 9, True, mode=0o755),
            BaseEntry("dropped.py", 3, True),
            BaseEntry("weights.bin", 1024, False),
        ],
        files={"lodge-model.json": '{"edited": true}', "run.sh": "echo new\n", "added.py": "z"},
    )

    archive, fmt = build_archive(_model(), tree, _version("tar.gz"), _no_progress)

    with archive, tarfile.open(fileobj=archive, mode="r:gz") as tar:
        assert fmt == "tar.gz"
        members = {m.name: m for m in tar.getmembers()}
        assert set(members) == {
            "lodge-model.json",
            "run.sh",
            "weights.bin",
            "alias.bin",
            "added.py",
        }
        assert tar.extractfile("lodge-model.json").read() == b'{"edited": true}'  # type: ignore[union-attr]
        assert tar.extractfile("run.sh").read() == b"echo new\n"  # type: ignore[union-attr]
        assert members["run.sh"].mode == 0o755
        assert tar.extractfile("weights.bin").read() == bytes(range(256)) * 4  # type: ignore[union-attr]
        assert members["alias.bin"].issym() and members["alias.bin"].linkname == "weights.bin"


def test_a_draft_over_a_zip_base_drops_deleted_files(monkeypatch: pytest.MonkeyPatch) -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as source:
        source.writestr("lodge-model.json", "{}")
        source.writestr("dropped.py", "old")
        source.writestr("weights.bin", b"\x00\x01" * 100)
    base = buffer.getvalue()
    _serve_base(monkeypatch, base)
    tree = SourceTree(
        revision=2,
        base_version_id=None,
        base_entries=[
            BaseEntry("lodge-model.json", 2, True),
            BaseEntry("dropped.py", 3, True),
            BaseEntry("weights.bin", 200, False),
        ],
        files={"lodge-model.json": "{}"},
    )

    archive, fmt = build_archive(_model(), tree, _version("zip"), _no_progress)

    with archive:
        names = zipfile.ZipFile(archive).namelist()
        archive.seek(0)
        assert fmt == "zip"
        assert sorted(names) == ["lodge-model.json", "weights.bin"]
        assert zipfile.ZipFile(archive).read("weights.bin") == b"\x00\x01" * 100


def test_rebasing_after_a_build_keeps_locked_entries_and_lists_edited_files() -> None:
    tree = SourceTree(
        revision=4,
        base_version_id=None,
        base_entries=[BaseEntry("old.py", 3, True), BaseEntry("weights.bin", 9, False)],
        files={"new.py": "abc"},
    )

    result = rebased(tree, SimpleNamespace(id="version-id"))  # type: ignore[arg-type]

    assert result.base_version_id == "version-id"
    assert [(e.path, e.editable) for e in result.base_entries] == [
        ("weights.bin", False),
        ("new.py", True),
    ]
    assert result.deleted_paths == []
