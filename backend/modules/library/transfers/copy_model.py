"""Copy the complete editable model draft over an independently registered base."""

from __future__ import annotations

import io
import uuid
from collections.abc import Callable
from copy import deepcopy
from typing import Any

from fastapi import HTTPException
from sqlmodel import Session

from backend.core.auth.base import AuthUser
from backend.modules.library.transfers.blob_stream import CHUNK_BYTES, ObjectReadStream
from backend.modules.modeling.artifact_versions import BundleSource, register_bundle_version
from backend.modules.modeling.source_draft import (
    SourceTree,
    load_tree,
    locked_model,
    save_tree,
    source_key,
)
from backend.modules.modeling.source_service import _version_of
from backend.modules.object_storage import get_object_storage
from backend.modules.object_storage.transaction_writes import track_transaction_writes


def copy_model_source(
    session: Session,
    source: Any,
    target: Any,
    user: AuthUser,
    checkpoint: Callable[[], None],
) -> None:
    if not source.source_revision:
        return
    if user.principal_kind != "user":
        raise HTTPException(422, "Creating a model source version requires a user")
    # The immutable source object and its base must agree with one pinned head.
    source = locked_model(session, source, source.source_revision)
    checkpoint()
    tree = load_tree(source)
    if tree is None:
        raise HTTPException(409, "The model source changed")
    copied_base = None
    if tree.base_version_id is not None:
        base = _version_of(session, source, tree.base_version_id)
        reader = get_object_storage().range_reader(base.artifact_key)
        if reader.size != base.artifact_size_bytes:
            raise HTTPException(409, "The model source bundle is incomplete")
        fmt = ((base.training_summary or {}).get("bundle") or {}).get("format")
        if fmt not in {"tar.gz", "zip"}:
            raise HTTPException(409, "The model source bundle format is unavailable")

        def write_to(destination):
            with io.BufferedReader(ObjectReadStream(reader, checkpoint), CHUNK_BYTES) as stream:
                while data := stream.read(CHUNK_BYTES):
                    destination.write(data)

        copied_base = register_bundle_version(
            session,
            model=target,
            actor_id=uuid.UUID(user.user_id),
            source=BundleSource(
                filename=f"model-source.{fmt}",
                size_bytes=base.artifact_size_bytes,
                expected_sha256=base.artifact_sha256,
                write_to=write_to,
                origin={
                    "source": "library_copy",
                    "source_model_id": str(source.id),
                    "source_version_id": str(base.id),
                    "source_revision": tree.revision,
                },
                checkpoint=checkpoint,
            ),
        )
    checkpoint()
    track_transaction_writes(session, [source_key(target.id, 1)])
    save_tree(
        session,
        target,
        SourceTree(
            revision=0,
            base_version_id=copied_base.id if copied_base else None,
            base_entries=deepcopy(tree.base_entries),
            files=deepcopy(tree.files),
        ),
    )
    checkpoint()
    # The ordinary reader verifies the newly stored draft against its head hash.
    load_tree(target)
