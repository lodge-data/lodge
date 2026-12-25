"""Inspect an uploaded model code bundle before Lodge registers it.

A bundle is a ``.tar.gz`` or ``.zip`` archive holding the model's code (and
usually its weights) with ``lodge-model.json`` at its root. A self-hosted runner
extracts it on the operator's host and runs its entrypoint, so the archive must
not be able to write outside its extraction directory: absolute paths, ``..``
segments, backslashes, links that resolve outside the root, and device or FIFO
members are refused. The runner applies the same rules again before it
extracts. Member count and total extracted size are bounded so an archive
cannot expand without limit.
"""

from __future__ import annotations

import json
import posixpath
import re
import stat
import tarfile
import zipfile
from dataclasses import dataclass
from typing import IO, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

MANIFEST_NAME = "lodge-model.json"
#: The model card a bundle carries at its root: what the model does, how to run it, its inputs and
#: outputs, how it was evaluated and where it fails. Required, so every uploaded version has a card.
CARD_NAME = "MODEL_CARD.md"
MAX_CARD_BYTES = 256 * 1024
MAX_MEMBERS = 100_000
MAX_MANIFEST_BYTES = 64 * 1024
BundleFormat = Literal["tar.gz", "zip"]
_DRIVE = re.compile(r"^[A-Za-z]:")


class BundleError(ValueError):
    """The bundle is unsafe, malformed, or does not declare a valid contract."""


class BundleOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    format: Literal["parquet", "json"]


def _python_command(value: list[str]) -> list[str]:
    if value[0] != "python":
        raise ValueError(
            'entrypoint must start with "python"; the runner supplies the interpreter '
            "configured for its label"
        )
    for part in value:
        if not part or len(part) > 1024 or "\x00" in part:
            raise ValueError("entrypoint parts must be non-empty strings without NUL")
    return value


class BundleManifest(BaseModel):
    """``lodge-model.json``: how a runner starts the model and what it exchanges."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal[1]
    entrypoint: list[str] = Field(min_length=2, max_length=64)
    #: Entrypoints for the other things a runner can do with this bundle. A kind absent here is
    #: not offered: ``entrypoint`` serves batch prediction only.
    entrypoints: dict[Literal["evaluate", "train"], list[str]] = Field(default_factory=dict)
    inputs: dict[
        Literal["prediction", "context", "evaluation", "train"], Literal["video", "datatable"]
    ]
    outputs: dict[Literal["predictions", "metrics"], BundleOutput]

    @field_validator("entrypoint")
    @classmethod
    def _entrypoint(cls, value: list[str]) -> list[str]:
        return _python_command(value)

    @field_validator("entrypoints")
    @classmethod
    def _entrypoints(cls, value: dict[str, list[str]]) -> dict[str, list[str]]:
        for command in value.values():
            if len(command) < 2 or len(command) > 64:
                raise ValueError("an entrypoint needs between 2 and 64 parts")
            _python_command(command)
        return value

    @field_validator("inputs")
    @classmethod
    def _inputs(cls, value: dict[str, str]) -> dict[str, str]:
        if "prediction" not in value:
            raise ValueError("inputs must declare the prediction input")
        if value.get("context", "datatable") != "datatable":
            raise ValueError("the context input must be a datatable")
        return value

    @field_validator("outputs")
    @classmethod
    def _outputs(cls, value: dict[str, BundleOutput]) -> dict[str, BundleOutput]:
        if "predictions" not in value:
            raise ValueError("outputs must declare predictions")
        for name, expected in (("predictions", "parquet"), ("metrics", "json")):
            if name in value and value[name].format != expected:
                raise ValueError(f"the {name} output must be {expected}")
        return value

    @model_validator(mode="after")
    def _run_kinds_are_complete(self) -> "BundleManifest":
        if "evaluate" in self.entrypoints and (
            "evaluation" not in self.inputs or "metrics" not in self.outputs
        ):
            raise ValueError(
                "an evaluate entrypoint needs the evaluation input and the metrics output declared"
            )
        if "train" in self.entrypoints and "train" not in self.inputs:
            raise ValueError("a train entrypoint needs the train input declared")
        return self

    @property
    def run_kinds(self) -> list[str]:
        return ["batch_predict", *sorted(self.entrypoints)]


@dataclass(frozen=True)
class BundleInspection:
    format: BundleFormat
    manifest: BundleManifest
    manifest_bytes: bytes
    card_markdown: str
    member_count: int
    extracted_bytes: int


def bundle_format(filename: str) -> BundleFormat:
    lowered = filename.lower()
    if lowered.endswith((".tar.gz", ".tgz")):
        return "tar.gz"
    if lowered.endswith(".zip"):
        return "zip"
    raise BundleError("A model bundle must be a .tar.gz, .tgz, or .zip file")


def member_path(name: str) -> str:
    """The normalized relative path of an archive member, or BundleError."""

    if not name or "\x00" in name or "\\" in name:
        raise BundleError(f"Bundle member {name!r} has an invalid name")
    if name.startswith("/") or _DRIVE.match(name):
        raise BundleError(f"Bundle member {name!r} is an absolute path")
    trimmed = name
    while trimmed.startswith("./"):
        trimmed = trimmed[2:]
    trimmed = trimmed.rstrip("/")
    if any(segment == ".." for segment in trimmed.split("/")):
        raise BundleError(f"Bundle member {name!r} escapes the bundle directory")
    return posixpath.normpath(trimmed) if trimmed else "."


def _inside(path: str) -> bool:
    return path != ".." and not path.startswith("../") and not path.startswith("/")


def _check_link(path: str, target: str, *, hardlink: bool) -> None:
    if not target or target.startswith("/") or _DRIVE.match(target) or "\\" in target:
        raise BundleError(f"Bundle link {path!r} points to an absolute or invalid target")
    base = "" if hardlink else posixpath.dirname(path)
    resolved = posixpath.normpath(posixpath.join(base, target))
    if not _inside(resolved):
        raise BundleError(f"Bundle link {path!r} points outside the bundle directory")


class _Budget:
    def __init__(self, max_extracted_bytes: int) -> None:
        self.max_extracted_bytes = max_extracted_bytes
        self.members = 0
        self.extracted = 0
        self.seen: set[str] = set()

    def admit(self, path: str, size: int, *, directory: bool) -> None:
        self.members += 1
        if self.members > MAX_MEMBERS:
            raise BundleError(f"A model bundle may hold at most {MAX_MEMBERS} entries")
        if path != "." and not directory:
            if path in self.seen:
                raise BundleError(f"Bundle member {path!r} appears more than once")
            self.seen.add(path)
        self.extracted += max(0, size)
        if self.extracted > self.max_extracted_bytes:
            raise BundleError(f"The bundle expands past the {self.max_extracted_bytes} byte limit")


def _read_manifest(data: bytes | None) -> tuple[BundleManifest, bytes]:
    if data is None:
        raise BundleError(f"The bundle has no {MANIFEST_NAME} at its root")
    if len(data) > MAX_MANIFEST_BYTES:
        raise BundleError(f"{MANIFEST_NAME} is larger than {MAX_MANIFEST_BYTES} bytes")
    try:
        value: Any = json.loads(data)
        return BundleManifest.model_validate(value), data
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise BundleError(f"{MANIFEST_NAME} is not valid JSON") from exc
    except ValidationError as exc:
        problems = "; ".join(
            f"{'.'.join(str(part) for part in error['loc']) or 'document'}: {error['msg']}"
            for error in exc.errors()
        )
        raise BundleError(f"{MANIFEST_NAME} is invalid: {problems}") from exc


def _read_card(data: bytes | None) -> str:
    if data is None:
        raise BundleError(
            f"The bundle has no {CARD_NAME} at its root. Every model version needs a card: what it "
            "does, how to run it, its inputs and outputs, its evaluation and known failure modes."
        )
    if len(data) > MAX_CARD_BYTES:
        raise BundleError(f"{CARD_NAME} is larger than {MAX_CARD_BYTES} bytes")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise BundleError(f"{CARD_NAME} is not UTF-8 text") from exc
    if not text.strip():
        raise BundleError(f"{CARD_NAME} is empty")
    return text


def _inspect_tar(handle: IO[bytes], budget: _Budget) -> tuple[bytes | None, bytes | None]:
    manifest: bytes | None = None
    card: bytes | None = None
    try:
        with tarfile.open(fileobj=handle, mode="r:gz") as archive:
            for member in archive:
                path = member_path(member.name)
                if member.issym() or member.islnk():
                    _check_link(path, member.linkname, hardlink=member.islnk())
                    budget.admit(path, 0, directory=False)
                    continue
                if member.isdir():
                    budget.admit(path, 0, directory=True)
                    continue
                if not member.isreg():
                    raise BundleError(f"Bundle member {path!r} is not a regular file")
                budget.admit(path, member.size, directory=False)
                if path in (MANIFEST_NAME, CARD_NAME):
                    extracted = archive.extractfile(member)
                    if extracted is None:
                        raise BundleError(f"{path} cannot be read")
                    if path == MANIFEST_NAME:
                        manifest = extracted.read(MAX_MANIFEST_BYTES + 1)
                    else:
                        card = extracted.read(MAX_CARD_BYTES + 1)
    except (tarfile.TarError, EOFError, OSError) as exc:
        raise BundleError(f"The bundle is not a readable .tar.gz archive: {exc}") from exc
    return manifest, card


def _inspect_zip(handle: IO[bytes], budget: _Budget) -> tuple[bytes | None, bytes | None]:
    manifest: bytes | None = None
    card: bytes | None = None
    try:
        with zipfile.ZipFile(handle) as archive:
            for info in archive.infolist():
                path = member_path(info.filename)
                # Unix creators record the file type in the high bits; many
                # tools record permissions only, which means a plain entry.
                file_type = stat.S_IFMT(info.external_attr >> 16)
                if file_type == stat.S_IFLNK:
                    raise BundleError(f"Bundle member {path!r} is a symbolic link")
                if file_type not in (0, stat.S_IFREG, stat.S_IFDIR):
                    raise BundleError(f"Bundle member {path!r} is not a regular file")
                budget.admit(path, info.file_size, directory=info.is_dir())
                if path in (MANIFEST_NAME, CARD_NAME) and not info.is_dir():
                    with archive.open(info) as extracted:
                        if path == MANIFEST_NAME:
                            manifest = extracted.read(MAX_MANIFEST_BYTES + 1)
                        else:
                            card = extracted.read(MAX_CARD_BYTES + 1)
    except (zipfile.BadZipFile, zipfile.LargeZipFile, OSError) as exc:
        raise BundleError(f"The bundle is not a readable .zip archive: {exc}") from exc
    return manifest, card


def inspect_bundle(
    handle: IO[bytes], *, fmt: BundleFormat, max_extracted_bytes: int
) -> BundleInspection:
    """Validate every member and the bundle contract; the handle must be seekable."""

    budget = _Budget(max_extracted_bytes)
    handle.seek(0)
    if fmt == "tar.gz":
        data, card = _inspect_tar(handle, budget)
    else:
        data, card = _inspect_zip(handle, budget)
    manifest, manifest_bytes = _read_manifest(data)
    return BundleInspection(
        format=fmt,
        manifest=manifest,
        manifest_bytes=manifest_bytes,
        card_markdown=_read_card(card),
        member_count=budget.members,
        extracted_bytes=budget.extracted,
    )


__all__ = [
    "CARD_NAME",
    "MANIFEST_NAME",
    "BundleError",
    "BundleFormat",
    "BundleInspection",
    "BundleManifest",
    "bundle_format",
    "inspect_bundle",
    "member_path",
]
