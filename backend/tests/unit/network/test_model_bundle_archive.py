"""Uploaded model bundles: archive safety rules and the lodge-model.json contract."""

from __future__ import annotations

import io
import json
import stat
import tarfile
import zipfile
from typing import Any

import pytest

from backend.modules.modeling import bundle_archive
from backend.modules.modeling.bundle_archive import (
    BundleError,
    bundle_format,
    inspect_bundle,
    member_path,
)

MANIFEST: dict[str, Any] = {
    "schema_version": 1,
    "entrypoint": ["python", "-m", "possessions"],
    "inputs": {"prediction": "video", "context": "datatable"},
    "outputs": {"predictions": {"format": "parquet"}},
}
LIMIT = 10 * 1024 * 1024


def _tar(members: list[tarfile.TarInfo | tuple[str, bytes]]) -> io.BytesIO:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for member in members:
            if isinstance(member, tarfile.TarInfo):
                archive.addfile(member)
                continue
            name, data = member
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    buffer.seek(0)
    return buffer


def _link(name: str, target: str, kind: bytes = tarfile.SYMTYPE) -> tarfile.TarInfo:
    info = tarfile.TarInfo(name)
    info.type = kind
    info.linkname = target
    return info


def _manifest(value: dict[str, Any] | None = None) -> tuple[str, bytes]:
    return ("lodge-model.json", json.dumps(value or MANIFEST).encode())


CARD = b"# Possessions\n\nFinds possessions in a game video.\n"


def _card(data: bytes = CARD) -> tuple[str, bytes]:
    return ("MODEL_CARD.md", data)


def _zip(entries: list[tuple[str, bytes, int | None]]) -> io.BytesIO:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, data, mode in entries:
            info = zipfile.ZipInfo(name)
            if mode is not None:
                info.external_attr = mode << 16
            archive.writestr(info, data)
    buffer.seek(0)
    return buffer


def test_tar_bundle_with_package_and_internal_symlink_is_accepted() -> None:
    handle = _tar(
        [
            _manifest(),
            _card(),
            ("./possessions/__init__.py", b""),
            ("possessions/__main__.py", b"print('ok')\n"),
            ("weights/model.pt", b"0" * 1000),
            _link("possessions/weights", "../weights"),
        ]
    )

    inspection = inspect_bundle(handle, fmt="tar.gz", max_extracted_bytes=LIMIT)

    assert inspection.manifest.entrypoint == ["python", "-m", "possessions"]
    assert inspection.manifest.inputs == {"prediction": "video", "context": "datatable"}
    assert inspection.member_count == 6
    assert inspection.extracted_bytes == len(json.dumps(MANIFEST)) + len(CARD) + 12 + 1000
    assert inspection.card_markdown == CARD.decode()


def test_zip_bundle_is_accepted() -> None:
    handle = _zip(
        [
            ("lodge-model.json", json.dumps(MANIFEST).encode(), stat.S_IFREG | 0o644),
            ("MODEL_CARD.md", CARD, None),
            ("possessions/", b"", stat.S_IFDIR | 0o755),
            ("possessions/__main__.py", b"print(1)", None),
        ]
    )

    inspection = inspect_bundle(handle, fmt="zip", max_extracted_bytes=LIMIT)

    assert inspection.format == "zip"
    assert inspection.manifest.outputs["predictions"].format == "parquet"
    assert inspection.card_markdown == CARD.decode()


@pytest.mark.parametrize(
    ("members", "message"),
    [
        ([], "no MODEL_CARD.md"),
        ([("pkg/MODEL_CARD.md", CARD)], "no MODEL_CARD.md"),
        ([_card(b"  \n")], "is empty"),
        ([_card(b"\xff\xfe")], "not UTF-8"),
        ([_card(b"x" * (bundle_archive.MAX_CARD_BYTES + 1))], "larger than"),
    ],
)
def test_every_bundle_must_carry_a_model_card(members: list[Any], message: str) -> None:
    with pytest.raises(BundleError, match=message):
        inspect_bundle(_tar([_manifest(), *members]), fmt="tar.gz", max_extracted_bytes=LIMIT)


@pytest.mark.parametrize(
    ("member", "message"),
    [
        (("/etc/passwd", b"x"), "absolute path"),
        (("../escape.py", b"x"), "escapes"),
        (("pkg/../../escape.py", b"x"), "escapes"),
        (("pkg\\evil.py", b"x"), "invalid name"),
        (("C:/evil.py", b"x"), "absolute path"),
        (_link("pkg/out", "../../outside"), "outside the bundle"),
        (_link("pkg/abs", "/etc/passwd"), "absolute or invalid target"),
        (_link("hard", "../outside", tarfile.LNKTYPE), "outside the bundle"),
        (_link("dev", "", tarfile.CHRTYPE), "not a regular file"),
        (_link("fifo", "", tarfile.FIFOTYPE), "not a regular file"),
        (("lodge-model.json", b"{}"), "appears more than once"),
    ],
)
def test_unsafe_tar_members_are_refused(member: Any, message: str) -> None:
    handle = _tar([_manifest(), member])

    with pytest.raises(BundleError, match=message):
        inspect_bundle(handle, fmt="tar.gz", max_extracted_bytes=LIMIT)


@pytest.mark.parametrize(
    ("entry", "message"),
    [
        (("link", b"/etc/passwd", stat.S_IFLNK | 0o777), "symbolic link"),
        (("../x.py", b"x", None), "escapes"),
        (("/x.py", b"x", None), "absolute path"),
        (("pipe", b"", stat.S_IFIFO | 0o644), "not a regular file"),
    ],
)
def test_unsafe_zip_members_are_refused(entry: tuple[str, bytes, int | None], message: str) -> None:
    handle = _zip([("lodge-model.json", json.dumps(MANIFEST).encode(), None), entry])

    with pytest.raises(BundleError, match=message):
        inspect_bundle(handle, fmt="zip", max_extracted_bytes=LIMIT)


def test_bundles_are_bounded() -> None:
    big = _tar([_manifest(), ("weights.bin", b"0" * 2048)])
    with pytest.raises(BundleError, match="expands past"):
        inspect_bundle(big, fmt="tar.gz", max_extracted_bytes=1024)


def test_member_count_is_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(bundle_archive, "MAX_MEMBERS", 3)
    handle = _tar([_manifest(), _card(), ("a", b""), ("b", b"")])
    with pytest.raises(BundleError, match="at most 3 entries"):
        inspect_bundle(handle, fmt="tar.gz", max_extracted_bytes=LIMIT)


@pytest.mark.parametrize(
    ("manifest", "message"),
    [
        ({**MANIFEST, "schema_version": 2}, "schema_version"),
        ({**MANIFEST, "entrypoint": ["bash", "run.sh"]}, 'start with "python"'),
        ({**MANIFEST, "entrypoint": ["python"]}, "entrypoint"),
        ({**MANIFEST, "inputs": {"context": "datatable"}}, "prediction input"),
        ({**MANIFEST, "inputs": {"prediction": "video", "context": "video"}}, "context input"),
        ({**MANIFEST, "inputs": {"prediction": "audio"}}, "inputs"),
        ({**MANIFEST, "outputs": {"predictions": {"format": "csv"}}}, "outputs"),
        ({**MANIFEST, "extra": True}, "extra"),
    ],
)
def test_manifest_contract_is_enforced(manifest: dict[str, Any], message: str) -> None:
    handle = _tar([_manifest(manifest)])
    with pytest.raises(BundleError, match=message):
        inspect_bundle(handle, fmt="tar.gz", max_extracted_bytes=LIMIT)


def test_missing_or_malformed_manifest_is_refused() -> None:
    with pytest.raises(BundleError, match="no lodge-model.json"):
        inspect_bundle(_tar([("pkg/main.py", b"x")]), fmt="tar.gz", max_extracted_bytes=LIMIT)
    with pytest.raises(BundleError, match="not valid JSON"):
        inspect_bundle(
            _tar([("lodge-model.json", b"{not json")]), fmt="tar.gz", max_extracted_bytes=LIMIT
        )
    nested = _tar([("pkg/lodge-model.json", json.dumps(MANIFEST).encode())])
    with pytest.raises(BundleError, match="no lodge-model.json"):
        inspect_bundle(nested, fmt="tar.gz", max_extracted_bytes=LIMIT)


def test_corrupt_archives_are_refused() -> None:
    with pytest.raises(BundleError, match="readable .tar.gz"):
        inspect_bundle(io.BytesIO(b"not an archive"), fmt="tar.gz", max_extracted_bytes=LIMIT)
    with pytest.raises(BundleError, match="readable .zip"):
        inspect_bundle(io.BytesIO(b"not an archive"), fmt="zip", max_extracted_bytes=LIMIT)


def test_bundle_format_and_member_paths() -> None:
    assert bundle_format("model.TAR.GZ") == "tar.gz"
    assert bundle_format("model.tgz") == "tar.gz"
    assert bundle_format("model.zip") == "zip"
    with pytest.raises(BundleError, match=".tar.gz, .tgz, or .zip"):
        bundle_format("model.tar")
    assert member_path("./pkg/./main.py") == "pkg/main.py"
    assert member_path("pkg/") == "pkg"
    assert member_path("./") == "."


def test_card_documentation_nests_headings_but_not_code_and_closes_open_fences() -> None:
    from backend.modules.modeling.hugging_face_cards import _documentation_section

    section = _documentation_section("# Run it\n\n```bash\n# a shell comment\npython -m m\n")
    assert "### Run it" in section
    assert "# a shell comment" in section and "### a shell comment" not in section
    assert section.rstrip().endswith("```")
