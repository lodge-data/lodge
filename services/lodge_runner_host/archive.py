"""Safe extraction of model bundles (.tar.gz and .zip).

Every member is validated before anything is written. The rules match Lodge's
server-side bundle validator; tar extraction additionally uses the stdlib
"data" filter as a second line of defense.
"""

from __future__ import annotations

import posixpath
import re
import shutil
import stat
import tarfile
import zipfile
from dataclasses import dataclass
from pathlib import Path

from .logs import get_logger

log = get_logger(__name__)

MODEL_SPEC_NAME = "lodge-model.json"
_DRIVE_RE = re.compile(r"^[A-Za-z]:")
_ZIP_COPY_CHUNK_BYTES = 1024 * 1024
ARCHIVE_FORMATS = ("tar.gz", "zip")


class UnsafeArchiveError(Exception):
    """The archive is malformed or violates the safety rules."""


@dataclass(frozen=True)
class ArchiveLimits:
    max_total_bytes: int
    max_members: int


def normalize_member_name(name: str) -> str:
    """Validate one member name and return it normalized ("" means the root)."""
    if not name:
        raise UnsafeArchiveError("archive member with an empty name")
    if "\x00" in name:
        raise UnsafeArchiveError("archive member name contains NUL")
    if "\\" in name:
        raise UnsafeArchiveError(f"archive member name contains a backslash: {name!r}")
    if name.startswith("/") or _DRIVE_RE.match(name):
        raise UnsafeArchiveError(f"archive member has an absolute path: {name!r}")
    segments = [segment for segment in name.split("/") if segment not in ("", ".")]
    if ".." in segments:
        raise UnsafeArchiveError(f"archive member path contains '..': {name!r}")
    return "/".join(segments)


def _resolve_inside(target: str, description: str) -> str:
    """Normalize a link target relative to the archive root; reject escapes."""
    if not target:
        raise UnsafeArchiveError(f"{description} has an empty link target")
    if "\x00" in target or "\\" in target:
        raise UnsafeArchiveError(f"{description} has an invalid link target")
    if target.startswith("/") or _DRIVE_RE.match(target):
        raise UnsafeArchiveError(f"{description} has an absolute link target")
    resolved = posixpath.normpath(target)
    if resolved == ".." or resolved.startswith("../"):
        raise UnsafeArchiveError(f"{description} points outside the bundle")
    return resolved


def _check_tar_member(member: tarfile.TarInfo) -> int:
    """Validate one tar member; return the bytes it contributes to the size cap."""
    name = normalize_member_name(member.name)
    if member.isreg():
        if not name:
            raise UnsafeArchiveError("regular file member resolves to the archive root")
        return member.size
    if member.isdir():
        return 0
    if member.issym():
        if not name:
            raise UnsafeArchiveError("symlink at the archive root")
        target = member.linkname
        if target.startswith("/") or _DRIVE_RE.match(target):
            raise UnsafeArchiveError(f"symlink {name!r} has an absolute link target")
        _resolve_inside(posixpath.join(posixpath.dirname(name), target), f"symlink {name!r}")
        return 0
    if member.islnk():
        if not name:
            raise UnsafeArchiveError("hardlink at the archive root")
        _resolve_inside(member.linkname, f"hardlink {name!r}")
        return 0
    if member.ischr() or member.isblk():
        raise UnsafeArchiveError(f"device member {member.name!r} is not allowed")
    if member.isfifo():
        raise UnsafeArchiveError(f"FIFO member {member.name!r} is not allowed")
    raise UnsafeArchiveError(f"unsupported tar member type for {member.name!r}")


def _enforce_limits(count: int, total: int, limits: ArchiveLimits) -> None:
    if count > limits.max_members:
        raise UnsafeArchiveError(f"archive has more than {limits.max_members} members")
    if total > limits.max_total_bytes:
        raise UnsafeArchiveError(
            f"archive expands to more than the {limits.max_total_bytes}-byte limit"
        )


def _extract_tar(archive: Path, dest: Path, limits: ArchiveLimits) -> set[str]:
    names: set[str] = set()
    try:
        with tarfile.open(archive, "r:gz") as tar:
            members: list[tarfile.TarInfo] = []
            total = 0
            for member in tar:
                total += _check_tar_member(member)
                members.append(member)
                _enforce_limits(len(members), total, limits)
                names.add(normalize_member_name(member.name))
            tar.extractall(dest, members=members, filter="data")
    except tarfile.FilterError as exc:
        raise UnsafeArchiveError(f"unsafe tar member: {exc}") from exc
    except (tarfile.TarError, EOFError, OSError) as exc:
        raise UnsafeArchiveError(f"cannot read tar.gz archive: {exc}") from exc
    return names


def _check_zip_member_type(info: zipfile.ZipInfo) -> None:
    """Reject symlinks and special files; type 0 (permission-only or DOS zips) is plain."""
    file_type = stat.S_IFMT(info.external_attr >> 16)
    if file_type == stat.S_IFLNK:
        raise UnsafeArchiveError(f"zip member {info.filename!r} is a symlink")
    if file_type not in (0, stat.S_IFREG, stat.S_IFDIR):
        raise UnsafeArchiveError(f"zip member {info.filename!r} is a special file")


def _check_zip(
    archive_zip: zipfile.ZipFile, limits: ArchiveLimits
) -> list[tuple[str, zipfile.ZipInfo]]:
    infos = archive_zip.infolist()
    _enforce_limits(len(infos), 0, limits)
    total = 0
    checked: list[tuple[str, zipfile.ZipInfo]] = []
    for info in infos:
        name = normalize_member_name(info.filename)
        _check_zip_member_type(info)
        if not info.is_dir():
            if not name:
                raise UnsafeArchiveError("zip file member resolves to the archive root")
            total += info.file_size
        _enforce_limits(len(checked) + 1, total, limits)
        checked.append((name, info))
    return checked


def _write_zip_member(archive_zip: zipfile.ZipFile, info: zipfile.ZipInfo, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    remaining = info.file_size
    with archive_zip.open(info) as source, target.open("wb") as sink:
        while chunk := source.read(min(_ZIP_COPY_CHUNK_BYTES, remaining + 1)):
            remaining -= len(chunk)
            if remaining < 0:
                raise UnsafeArchiveError(
                    f"zip member {info.filename!r} expands beyond its declared size"
                )
            sink.write(chunk)
    if remaining != 0:
        raise UnsafeArchiveError(f"zip member {info.filename!r} is shorter than declared")


def _extract_zip(archive: Path, dest: Path, limits: ArchiveLimits) -> set[str]:
    names: set[str] = set()
    root = dest.resolve()
    try:
        with zipfile.ZipFile(archive) as archive_zip:
            for name, info in _check_zip(archive_zip, limits):
                names.add(name)
                target = dest / name if name else dest
                # Zip has no links, so a lexical check is exact; resolve() is a backstop.
                if not target.resolve().is_relative_to(root):
                    raise UnsafeArchiveError(f"zip member {info.filename!r} escapes the bundle")
                if info.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                else:
                    if target.is_dir():
                        raise UnsafeArchiveError(
                            f"zip member {info.filename!r} collides with a directory"
                        )
                    _write_zip_member(archive_zip, info, target)
    except (zipfile.BadZipFile, zipfile.LargeZipFile, EOFError, OSError, RuntimeError) as exc:
        raise UnsafeArchiveError(f"cannot read zip archive: {exc}") from exc
    return names


def extract_bundle(archive: Path, archive_format: str, dest: Path, limits: ArchiveLimits) -> None:
    """Validate and extract `archive` into the empty directory `dest`.

    On any rejection the partially extracted directory is removed.
    """
    if archive_format not in ARCHIVE_FORMATS:
        raise UnsafeArchiveError(f"unsupported bundle format {archive_format!r}")
    dest.mkdir(mode=0o700, parents=True, exist_ok=False)
    try:
        if archive_format == "tar.gz":
            names = _extract_tar(archive, dest, limits)
        else:
            names = _extract_zip(archive, dest, limits)
        if MODEL_SPEC_NAME not in names:
            raise UnsafeArchiveError(f"{MODEL_SPEC_NAME} is missing from the archive root")
    except BaseException:
        shutil.rmtree(dest, ignore_errors=True)
        raise
    log.info("extracted %d archive members", len(names))
