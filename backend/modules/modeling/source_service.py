"""Start, read and build a model's editable source."""

from __future__ import annotations

import hashlib
import re
import uuid
from dataclasses import dataclass
from typing import IO

from sqlmodel import Session

from backend.models.modeling.lifecycle import ModelAsset, ModelVersion
from backend.modules.modeling.artifact_versions import record_bundle_version
from backend.modules.modeling.bundle_staging import BundleSource, StagedBundle
from backend.modules.modeling.errors import ModelAdmissionError
from backend.modules.modeling.source_bundle import (
    BaseProgress,
    build_archive,
    rebased,
    seed_from_template,
    seed_from_version,
)
from backend.modules.modeling.source_contracts import ModelSourceEntry, ModelSourceRead
from backend.modules.modeling.source_draft import (
    SourceTree,
    canonical_json,
    load_started_tree,
    locked_model,
    save_tree,
)


def source_read(tree: SourceTree | None) -> ModelSourceRead:
    if tree is None:
        return ModelSourceRead(revision=0, base_version_id=None, files={}, locked_entries=[])
    return ModelSourceRead(
        revision=tree.revision,
        base_version_id=tree.base_version_id,
        files=tree.files,
        locked_entries=[
            ModelSourceEntry(path=entry.path, size_bytes=entry.size_bytes)
            for entry in tree.base_entries
            if not entry.editable
        ],
    )


def readable_version(session: Session, model: ModelAsset, version_id: uuid.UUID) -> ModelVersion:
    """A version of ``model`` the caller may read, retired or not."""

    version = session.get(ModelVersion, version_id)
    if version is None or version.model_id != model.id:
        raise ModelAdmissionError(
            "model_version_not_found", "Model version not found", status_code=404
        )
    from backend.modules.modeling.snapshot_access import require_version

    require_version(session, version)
    return version


def _version_of(session: Session, model: ModelAsset, version_id: uuid.UUID) -> ModelVersion:
    """A version new work may start from: readable and not retired."""

    version = readable_version(session, model, version_id)
    if version.state == "retired":
        raise ModelAdmissionError(
            "model_version_not_found", "Model version not found", status_code=404
        )
    return version


def start_base(
    session: Session, model: ModelAsset, *, version_id: uuid.UUID | None
) -> ModelVersion | None:
    """Admit starting the draft; the version to seed it from, or None for the template."""

    _require_video_model(model)
    return _version_of(session, model, version_id) if version_id is not None else None


def seed_source(model: ModelAsset, base: ModelVersion | None, progress: BaseProgress) -> SourceTree:
    """The draft a start writes: the base version's text files, or the template. No database."""

    return seed_from_version(model, base, progress) if base is not None else seed_from_template()


def started_payload_sha256(tree: SourceTree, expected_revision: int) -> str:
    """The head hash the model holds once ``tree`` is saved over ``expected_revision``."""

    saved = SourceTree(
        revision=expected_revision + 1,
        base_version_id=tree.base_version_id,
        base_entries=tree.base_entries,
        files=tree.files,
    )
    return hashlib.sha256(canonical_json(saved.to_object())).hexdigest()


def save_started_source(
    session: Session, model: ModelAsset, tree: SourceTree, *, expected_revision: int
) -> SourceTree:
    """Replace the draft with ``tree`` (not committed); refused if the draft moved on."""

    locked = locked_model(session, model, expected_revision)
    return save_tree(session, locked, tree)


def _require_video_model(model: ModelAsset) -> None:
    if model.task_type != "video_events":
        raise ModelAdmissionError(
            "source_unsupported",
            "Only video events models are developed from editable source",
            status_code=409,
        )


def require_revision(model: ModelAsset, expected_revision: int) -> None:
    if model.source_revision != expected_revision:
        raise ModelAdmissionError(
            "source_revision_conflict",
            "The source changed since you opened it. Reload to see the latest revision.",
            status_code=409,
        )


def _bundle_filename(model: ModelAsset, revision: int, fmt: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", model.name).strip("-.") or "model"
    return f"{slug}-r{revision}.{fmt}"


@dataclass(frozen=True)
class DraftBuild:
    """The saved draft a build packs, read at the revision the build was asked for."""

    tree: SourceTree
    base: ModelVersion | None
    source_sha256: str | None


def draft_to_build(session: Session, model: ModelAsset, *, expected_revision: int) -> DraftBuild:
    """Admit building the draft at ``expected_revision`` and read what the build packs."""

    _require_video_model(model)
    require_revision(model, expected_revision)
    tree = load_started_tree(model)
    base = _version_of(session, model, tree.base_version_id) if tree.base_version_id else None
    return DraftBuild(tree=tree, base=base, source_sha256=model.source_sha256)


def build_source(
    model: ModelAsset, draft: DraftBuild, progress: BaseProgress
) -> tuple[IO[bytes], BundleSource]:
    """Pack the draft over its base bundle into a temp file and describe it for staging.

    No database work. The caller closes the returned file once the bundle is staged.
    """

    archive, fmt = build_archive(model, draft.tree, draft.base, progress)
    size = archive.seek(0, 2)
    archive.seek(0)
    return archive, BundleSource(
        filename=_bundle_filename(model, draft.tree.revision, fmt),
        size_bytes=size,
        local_file=archive,
        origin={
            "source": "editor",
            "source_revision": draft.tree.revision,
            "source_sha256": draft.source_sha256,
            "base_version_id": str(draft.tree.base_version_id)
            if draft.tree.base_version_id
            else None,
        },
    )


def record_built_version(
    session: Session,
    model: ModelAsset,
    draft: DraftBuild,
    staged: StagedBundle,
    *,
    actor_id: uuid.UUID,
) -> ModelVersion:
    """Record the built bundle as the next candidate version and rebase the draft on it.

    Not committed. Refused if the draft moved on while the bundle was being built.
    """

    locked = locked_model(session, model, draft.tree.revision)
    version = record_bundle_version(session, model=locked, staged=staged, actor_id=actor_id)
    save_tree(session, locked, rebased(draft.tree, version))
    return version


__all__ = [
    "DraftBuild",
    "build_source",
    "draft_to_build",
    "record_built_version",
    "require_revision",
    "save_started_source",
    "seed_source",
    "source_read",
    "start_base",
    "started_payload_sha256",
]
