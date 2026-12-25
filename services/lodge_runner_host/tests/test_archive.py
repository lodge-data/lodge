"""Archive safety rules and lodge-model.json validation."""

from __future__ import annotations

import io
import json
import tarfile
import zipfile
from collections.abc import Callable
from pathlib import Path

import pytest

from lodge_runner_host.archive import (
    ArchiveLimits,
    UnsafeArchiveError,
    extract_bundle,
    normalize_member_name,
)
from lodge_runner_host.spec import ModelSpecError, load_model_spec, parse_model_spec
from lodge_runner_host.tests.fakes import (
    BUNDLE_URL,
    MODEL_SPEC,
    TABLE_URL,
    VIDEO_URL,
    Blob,
    FakeLodge,
    add_member,
    bundle_files,
    make_claim,
    make_tar_gz,
    make_zip,
    run_host,
)

LIMITS = ArchiveLimits(max_total_bytes=10_000_000, max_members=1000)


def _tar_with(extra: Callable[[tarfile.TarFile], None]) -> bytes:
    return make_tar_gz(bundle_files(), extra)


def _raw_member(name: str, data: bytes = b"x") -> Callable[[tarfile.TarFile], None]:
    def add(tar: tarfile.TarFile) -> None:
        info = tarfile.TarInfo(name)
        info.size = len(data)
        tar.addfile(info, io.BytesIO(data))

    return add


UNSAFE_TARS = {
    "absolute path": _raw_member("/etc/evil"),
    "dotdot": _raw_member("fakemodel/../../evil"),
    "backslash": _raw_member("fakemodel\\evil"),
    "drive letter": _raw_member("C:/evil"),
    "symlink escaping": lambda tar: add_member(tar, "link", tarfile.SYMTYPE, "../outside"),
    "nested symlink escaping": lambda tar: add_member(
        tar, "fakemodel/link", tarfile.SYMTYPE, "../../outside"
    ),
    "absolute symlink": lambda tar: add_member(tar, "link", tarfile.SYMTYPE, "/etc/passwd"),
    "hardlink escaping": lambda tar: add_member(tar, "hard", tarfile.LNKTYPE, "../outside"),
    "absolute hardlink": lambda tar: add_member(tar, "hard", tarfile.LNKTYPE, "/etc/passwd"),
    "char device": lambda tar: add_member(tar, "dev", tarfile.CHRTYPE),
    "block device": lambda tar: add_member(tar, "blk", tarfile.BLKTYPE),
    "fifo": lambda tar: add_member(tar, "pipe", tarfile.FIFOTYPE),
}


@pytest.mark.parametrize("case", sorted(UNSAFE_TARS))
def test_unsafe_tar_is_rejected(tmp_path: Path, case: str) -> None:
    archive = tmp_path / "bundle.tar.gz"
    archive.write_bytes(_tar_with(UNSAFE_TARS[case]))
    dest = tmp_path / "bundle"
    with pytest.raises(UnsafeArchiveError):
        extract_bundle(archive, "tar.gz", dest, LIMITS)
    assert not dest.exists()
    assert not (tmp_path / "outside").exists()


def test_symlink_chain_escape_is_caught_by_data_filter(tmp_path: Path) -> None:
    # Each link looks inside the root lexically, but together they climb out.
    def add(tar: tarfile.TarFile) -> None:
        add_member(tar, "sub/up", tarfile.SYMTYPE, "..")
        add_member(tar, "hop", tarfile.SYMTYPE, "sub/up/..")

    archive = tmp_path / "bundle.tar.gz"
    archive.write_bytes(_tar_with(add))
    with pytest.raises(UnsafeArchiveError):
        extract_bundle(archive, "tar.gz", tmp_path / "bundle", LIMITS)


def test_symlink_and_hardlink_inside_root_are_allowed(tmp_path: Path) -> None:
    def add(tar: tarfile.TarFile) -> None:
        add_member(tar, "fakemodel/alias.py", tarfile.SYMTYPE, "__init__.py")
        add_member(tar, "top-alias.json", tarfile.SYMTYPE, "./lodge-model.json")
        add_member(tar, "hard.py", tarfile.LNKTYPE, "fakemodel/__main__.py")

    archive = tmp_path / "bundle.tar.gz"
    archive.write_bytes(_tar_with(add))
    dest = tmp_path / "bundle"
    extract_bundle(archive, "tar.gz", dest, LIMITS)
    assert (dest / "fakemodel" / "alias.py").is_symlink()
    assert (dest / "hard.py").read_bytes() == (dest / "fakemodel" / "__main__.py").read_bytes()


def test_tar_with_dot_prefixed_names_extracts(tmp_path: Path) -> None:
    files = {f"./{name}": data for name, data in bundle_files().items()}
    archive = tmp_path / "bundle.tar.gz"
    archive.write_bytes(make_tar_gz(files, lambda tar: add_member(tar, "./", tarfile.DIRTYPE)))
    dest = tmp_path / "bundle"
    extract_bundle(archive, "tar.gz", dest, LIMITS)
    assert load_model_spec(dest).entrypoint == ("python", "-m", "fakemodel")


def test_zip_symlink_is_rejected(tmp_path: Path) -> None:
    archive = tmp_path / "bundle.zip"
    archive.write_bytes(make_zip(bundle_files(), symlinks={"link": "fakemodel"}))
    with pytest.raises(UnsafeArchiveError, match="symlink"):
        extract_bundle(archive, "zip", tmp_path / "bundle", LIMITS)


@pytest.mark.parametrize("name", ["../evil", "/abs", "a\\b", "x/../../y"])
def test_zip_unsafe_names_are_rejected(tmp_path: Path, name: str) -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive_zip:
        for member, data in bundle_files().items():
            archive_zip.writestr(member, data)
        archive_zip.writestr(zipfile.ZipInfo(name), b"evil")
    archive = tmp_path / "bundle.zip"
    archive.write_bytes(buffer.getvalue())
    with pytest.raises(UnsafeArchiveError):
        extract_bundle(archive, "zip", tmp_path / "bundle", LIMITS)


def test_size_cap_and_member_cap(tmp_path: Path) -> None:
    archive = tmp_path / "bundle.tar.gz"
    archive.write_bytes(make_tar_gz({**bundle_files(), "big.bin": b"\0" * 5000}))
    with pytest.raises(UnsafeArchiveError, match="limit"):
        extract_bundle(archive, "tar.gz", tmp_path / "a", ArchiveLimits(4000, 1000))
    with pytest.raises(UnsafeArchiveError, match="more than 2 members"):
        extract_bundle(archive, "tar.gz", tmp_path / "b", ArchiveLimits(10**9, 2))
    zipped = tmp_path / "bundle.zip"
    zipped.write_bytes(make_zip({**bundle_files(), "big.bin": b"\0" * 5000}))
    with pytest.raises(UnsafeArchiveError, match="limit"):
        extract_bundle(zipped, "zip", tmp_path / "c", ArchiveLimits(4000, 1000))
    with pytest.raises(UnsafeArchiveError, match="more than 2 members"):
        extract_bundle(zipped, "zip", tmp_path / "d", ArchiveLimits(10**9, 2))


def test_missing_model_spec_and_corrupt_archive(tmp_path: Path) -> None:
    archive = tmp_path / "bundle.tar.gz"
    archive.write_bytes(make_tar_gz({"other.json": b"{}"}))
    with pytest.raises(UnsafeArchiveError, match="lodge-model.json is missing"):
        extract_bundle(archive, "tar.gz", tmp_path / "a", LIMITS)
    archive.write_bytes(b"not an archive")
    with pytest.raises(UnsafeArchiveError, match="cannot read"):
        extract_bundle(archive, "tar.gz", tmp_path / "b", LIMITS)
    with pytest.raises(UnsafeArchiveError, match="cannot read"):
        extract_bundle(archive, "zip", tmp_path / "c", LIMITS)


def test_member_name_normalization() -> None:
    assert normalize_member_name("./a/./b") == "a/b"
    assert normalize_member_name("./") == ""
    for bad in ["", "a\x00b", "/x", "C:x", "a/../b", "..", "a\\b"]:
        with pytest.raises(UnsafeArchiveError):
            normalize_member_name(bad)


@pytest.mark.parametrize(
    ("mutation", "message"),
    [
        ({"schema_version": 2}, "schema_version"),
        ({"schema_version": True}, "schema_version"),
        ({"entrypoint": ["python"]}, "entrypoint"),
        ({"entrypoint": ["bash", "run.sh"]}, "entrypoint\\[0\\]"),
        ({"entrypoint": ["python", 3]}, "entrypoint"),
        ({"entrypoint": "python -m x"}, "entrypoint"),
        ({"inputs": {"prediction": "audio"}}, "inputs"),
        ({"inputs": []}, "inputs"),
        ({"outputs": {"predictions": {"format": "csv"}}}, "parquet"),
        ({"outputs": {}}, "parquet"),
    ],
)
def test_model_spec_validation(mutation: dict[str, object], message: str) -> None:
    with pytest.raises(ModelSpecError, match=message):
        parse_model_spec({**MODEL_SPEC, **mutation})


def test_model_spec_invalid_json(tmp_path: Path) -> None:
    (tmp_path / "lodge-model.json").write_text("{nope")
    with pytest.raises(ModelSpecError, match="not valid UTF-8 JSON"):
        load_model_spec(tmp_path)


def _serve(fake: FakeLodge, bundle: bytes) -> None:
    fake.blobs[BUNDLE_URL] = Blob(bundle)
    fake.blobs[VIDEO_URL] = Blob(b"video")
    fake.blobs[TABLE_URL] = Blob(b"table")


@pytest.mark.parametrize(
    ("bundle_factory", "artifact_format", "expected"),
    [
        (lambda: _tar_with(_raw_member("/etc/evil")), "tar.gz", "absolute path"),
        (
            lambda: _tar_with(lambda tar: add_member(tar, "l", tarfile.SYMTYPE, "../x")),
            "tar.gz",
            "outside the bundle",
        ),
        (
            lambda: _tar_with(lambda tar: add_member(tar, "h", tarfile.LNKTYPE, "../x")),
            "tar.gz",
            "outside the bundle",
        ),
        (lambda: _tar_with(lambda tar: add_member(tar, "d", tarfile.CHRTYPE)), "tar.gz", "device"),
        (lambda: make_zip(bundle_files(), symlinks={"l": "x"}), "zip", "symlink"),
    ],
)
def test_unsafe_bundle_completes_failed(
    fake: FakeLodge,
    tmp_path: Path,
    bundle_factory: Callable[[], bytes],
    artifact_format: str,
    expected: str,
) -> None:
    bundle = bundle_factory()
    _serve(fake, bundle)
    probe = tmp_path / "probe.json"
    fake.claim_responses.append(
        make_claim(
            bundle=bundle,
            video=b"video",
            table=b"table",
            params={"probe": str(probe)},
            artifact_format=artifact_format,
        )
    )

    assert run_host(fake, tmp_path / "work") == 0

    complete = fake.completes[0]
    assert complete["status"] == "failed"
    assert complete["error_message"].startswith("bundle archive rejected:")
    assert expected in complete["error_message"]
    assert not probe.exists()
    assert list((tmp_path / "work" / "runs").iterdir()) == []


def test_invalid_model_spec_completes_failed(fake: FakeLodge, tmp_path: Path) -> None:
    files = bundle_files()
    files["lodge-model.json"] = json.dumps({**MODEL_SPEC, "entrypoint": ["node", "x"]}).encode()
    bundle = make_tar_gz(files)
    _serve(fake, bundle)
    fake.claim_responses.append(make_claim(bundle=bundle, video=b"video", table=b"table"))

    assert run_host(fake, tmp_path / "work") == 0

    message = fake.completes[0]["error_message"]
    assert message.startswith("invalid bundle: lodge-model.json entrypoint[0]")


def test_input_roles_must_match_spec(fake: FakeLodge, tmp_path: Path) -> None:
    files = bundle_files()
    spec = {**MODEL_SPEC, "inputs": {"prediction": "datatable", "context": "datatable"}}
    files["lodge-model.json"] = json.dumps(spec).encode()
    bundle = make_tar_gz(files)
    _serve(fake, bundle)
    fake.claim_responses.append(make_claim(bundle=bundle, video=b"video", table=b"table"))

    assert run_host(fake, tmp_path / "work") == 0

    message = fake.completes[0]["error_message"]
    assert "input role 'prediction' is a video but lodge-model.json expects datatable" in message


def _zip_with_modes(modes: dict[str, int]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive_zip:
        for member, data in bundle_files().items():
            archive_zip.writestr(member, data)
        for name, mode in modes.items():
            info = zipfile.ZipInfo(name)
            info.external_attr = mode << 16
            archive_zip.writestr(info, b"data")
    return buffer.getvalue()


@pytest.mark.parametrize(
    ("mode", "message"),
    [(0o010644, "special file"), (0o020644, "special file"), (0o140644, "special file")],
)
def test_zip_special_file_types_are_rejected(tmp_path: Path, mode: int, message: str) -> None:
    archive = tmp_path / "bundle.zip"
    archive.write_bytes(_zip_with_modes({"special": mode}))
    with pytest.raises(UnsafeArchiveError, match=message):
        extract_bundle(archive, "zip", tmp_path / "bundle", LIMITS)


def test_zip_permission_only_and_typed_regular_entries_are_accepted(tmp_path: Path) -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive_zip:
        for member, data in bundle_files().items():
            # writestr with a bare ZipInfo records 0o600 with no file-type bits.
            archive_zip.writestr(zipfile.ZipInfo(member), data)
        typed = zipfile.ZipInfo("typed.txt")
        typed.external_attr = 0o100644 << 16
        archive_zip.writestr(typed, b"typed")
        dos = zipfile.ZipInfo("dos.txt")
        dos.external_attr = 0
        archive_zip.writestr(dos, b"dos")
    archive = tmp_path / "bundle.zip"
    archive.write_bytes(buffer.getvalue())
    assert zipfile.ZipInfo("x").external_attr >> 16 in (0, 0o600)
    dest = tmp_path / "bundle"
    extract_bundle(archive, "zip", dest, LIMITS)
    assert (dest / "typed.txt").read_bytes() == b"typed"
    assert (dest / "dos.txt").read_bytes() == b"dos"
    assert load_model_spec(dest).inputs == MODEL_SPEC["inputs"]
