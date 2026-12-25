"""Project tag label bulk mutation routes."""

from __future__ import annotations

import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import delete, select, update
from sqlmodel import col

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    parse_actor,
    verify_project_capability,
    verify_project_export_controls,
)
from backend.core.auth.base import AuthUser
from backend.models.assets.tags import AssetTag, validate_color_hex
from backend.modules.events.bus import build_domain_event, publish_and_persist

project_router = APIRouter()


class TagLabelDeleteRequest(BaseModel):
    """Body for ``POST /projects/{pid}/tags/labels/delete``.

    Same length bounds as :class:`AssetTagCreate.label` so a fuzz
    client gets 422 before the SQL runs.
    """

    label: str = Field(min_length=1, max_length=128)


class TagLabelDeleteResponse(BaseModel):
    """Bulk-delete outcome."""

    deleted_count: int


@project_router.post(
    "/labels/delete",
    response_model=TagLabelDeleteResponse,
)
def delete_label_bulk(
    project_id: uuid.UUID,
    body: TagLabelDeleteRequest,
    user: AuthUser = Depends(get_current_user),
) -> TagLabelDeleteResponse:
    """Retire a label across an entire project.

    Deletes every ``asset_tag`` row carrying ``label`` in the
    project. Use case: an admin retiring a deprecated taxonomy
    ("``q1``", "``draft``" → drop entirely) without preserving a
    rename target. The existing :func:`rename_tag` endpoint
    handles the "merge into another label" case; this is the
    pure-deletion path.

    Idempotent: re-running on a project that no longer has the
    label returns ``{deleted_count: 0}`` rather than 404. The
    ``asset.tag.label_deleted`` audit event still fires either
    way so the operator's intent is recorded regardless of the
    data state at call time.

    POST + body (instead of DELETE on a path) so labels with
    URL-unsafe characters (spaces, slashes, query separators)
    don't need percent-encoding hacks. The label is in the
    request body where it round-trips losslessly.
    """
    with get_session() as session:
        verify_project_capability(session, project_id, user, "asset.write.content")
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        actor_id = parse_actor(user)
        delete_stmt = delete(AssetTag).where(
            col(AssetTag.project_id) == project_id,
            col(AssetTag.label) == body.label,
        )
        result = session.execute(delete_stmt, execution_options={"synchronize_session": False})
        deleted_count = int(result.rowcount or 0)  # type: ignore[attr-defined]
        # Audit emission: one event per bulk-delete operation, NOT
        # per affected row. The payload carries the label + count
        # so an auditor can reconstruct what disappeared without
        # joining against the tags table at the audit timestamp
        # (the rows are gone by then).
        publish_and_persist(
            session,
            build_domain_event(
                verb="asset.tag.label_deleted",
                actor_id=actor_id,
                project_id=project_id,
                payload={
                    "label": body.label,
                    "deleted_count": deleted_count,
                },
            ),
        )
        session.commit()
    return TagLabelDeleteResponse(deleted_count=deleted_count)


class TagRenameRequest(BaseModel):
    """Body for ``POST /projects/{pid}/tags/rename``.

    ``old_label`` is the existing label to rewrite. ``new_label`` is
    the target. Both validated against the same min/max as
    :class:`AssetTagCreate.label` so a fuzz-test client gets 422
    before the SQL runs.
    """

    old_label: str = Field(min_length=1, max_length=128)
    new_label: str = Field(min_length=1, max_length=128)


class TagRenameResponse(BaseModel):
    """Bulk-rename outcome.

    ``renamed`` is the number of tag rows whose label was rewritten
    (assets that had ``old_label`` but not ``new_label``).
    ``merged`` is the number of rows DELETED to avoid the
    ``(project_id, asset_kind, asset_id, label)`` unique-constraint
    violation that would otherwise fire on assets carrying both
    labels — the existing ``new_label`` row stays; the conflicting
    ``old_label`` row is removed.
    """

    renamed: int
    merged: int


@project_router.post(
    "/rename",
    response_model=TagRenameResponse,
)
def rename_tag(
    project_id: uuid.UUID,
    body: TagRenameRequest,
    user: AuthUser = Depends(get_current_user),
) -> TagRenameResponse:
    """Bulk-rename a tag across an entire project.

    Replaces what would otherwise be a "list assets with old label
    + delete each + create new" round-trip-per-asset workflow. One
    request handles taxonomy cleanup ("merge ``draft`` and
    ``Draft`` after a casing inconsistency"; "rename ``q4-rev`` to
    ``q4-revenue``") atomically.

    Conflict handling: if some assets carry BOTH labels (the user
    pre-emptively added the new label to some), those duplicates
    are MERGED — the conflicting ``old_label`` row is deleted and
    the existing ``new_label`` row stays. The ``merged`` count in
    the response surfaces this so the operator sees what
    happened.

    Idempotent: a re-run with the same params on a
    fully-renamed-already project returns ``{renamed: 0, merged: 0}``
    rather than 404. The audit event still fires either way so the
    re-run is recorded.
    """
    if body.old_label == body.new_label:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="old_label and new_label must differ",
        )
    with get_session() as session:
        verify_project_capability(session, project_id, user, "asset.write.content")
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        actor_id = parse_actor(user)
        # Step 1: delete the (asset, old_label) rows that already
        # have an (asset, new_label) row — these would violate the
        # unique constraint on UPDATE. We do this first so the
        # subsequent UPDATE has a clean run.
        asset_kind_col = col(AssetTag.asset_kind)
        asset_id_col = col(AssetTag.asset_id)
        existing_new_assets = select(asset_kind_col, asset_id_col).where(
            col(AssetTag.project_id) == project_id,
            col(AssetTag.label) == body.new_label,
        )
        from sqlalchemy import tuple_

        delete_stmt = delete(AssetTag).where(
            col(AssetTag.project_id) == project_id,
            col(AssetTag.label) == body.old_label,
            tuple_(asset_kind_col, asset_id_col).in_(existing_new_assets),
        )
        merged_result = session.execute(
            delete_stmt, execution_options={"synchronize_session": False}
        )
        merged_count = int(merged_result.rowcount or 0)  # type: ignore[attr-defined]
        # Step 2: UPDATE the remaining old_label rows. By this point
        # there's no asset that has both, so the unique constraint
        # is safe.
        update_stmt = (
            update(AssetTag)
            .where(
                col(AssetTag.project_id) == project_id,
                col(AssetTag.label) == body.old_label,
            )
            .values(label=body.new_label)
        )
        update_result = session.execute(
            update_stmt, execution_options={"synchronize_session": False}
        )
        renamed_count = int(update_result.rowcount or 0)  # type: ignore[attr-defined]
        # Audit emission: one event per rename operation, NOT per
        # affected row. The payload carries both labels + counts so
        # an auditor can reconstruct what changed without joining
        # against the asset_tag table at the audit timestamp.
        publish_and_persist(
            session,
            build_domain_event(
                verb="asset.tag.renamed",
                actor_id=actor_id,
                project_id=project_id,
                payload={
                    "old_label": body.old_label,
                    "new_label": body.new_label,
                    "renamed_count": renamed_count,
                    "merged_count": merged_count,
                },
            ),
        )
        session.commit()
    return TagRenameResponse(
        renamed=renamed_count,
        merged=merged_count,
    )


class TagLabelRecolorRequest(BaseModel):
    """Body for ``POST /projects/{pid}/tags/labels/recolor``.

    ``label`` selects every row in the project carrying that label.
    ``color`` is the new hex value (``None`` clears the column on
    every matching row). Color validation routes through the shared
    :func:`backend.models.assets.tags.validate_color_hex` so a future
    format change propagates uniformly across every tag write path.
    """

    label: str = Field(min_length=1, max_length=128)
    color: Optional[str] = Field(default=None, max_length=32)

    @field_validator("color")
    @classmethod
    def _color_is_hex(cls, value: Optional[str]) -> Optional[str]:
        return validate_color_hex(value)


class TagLabelRecolorResponse(BaseModel):
    """Bulk-recolor outcome.

    ``recolored_count`` reports rows whose color value actually
    CHANGED (not rows that matched the label) — a re-run with the
    same color returns ``0`` because Postgres ``IS DISTINCT FROM``
    filters out rows whose color already equals the target.
    """

    recolored_count: int


@project_router.post(
    "/labels/recolor",
    response_model=TagLabelRecolorResponse,
)
def recolor_label_bulk(
    project_id: uuid.UUID,
    body: TagLabelRecolorRequest,
    user: AuthUser = Depends(get_current_user),
) -> TagLabelRecolorResponse:
    """Bulk-recolor every tag row in the project carrying ``label``.

    Use case: enforcing taxonomy-level color consistency after
    multiple authors created tags with color drift. Symmetric with
    the bulk-rename / bulk-delete endpoints — same
    ``(project_id, label)`` selector, but updates ``color``.

    ``recolored_count`` reports rows whose value actually changed
    (handles ``NULL → '#xxx'`` and ``'#xxx' → NULL`` correctly via
    Postgres ``IS DISTINCT FROM``). Idempotent: a re-run with the
    same target color returns ``0``. The audit event still fires on
    zero so an operator's repeated intent is recorded — matches the
    rename + bulk-delete endpoints' "audit-on-zero" posture.
    """
    with get_session() as session:
        verify_project_capability(session, project_id, user, "asset.write.content")
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        actor_id = parse_actor(user)
        update_stmt = (
            update(AssetTag)
            .where(
                col(AssetTag.project_id) == project_id,
                col(AssetTag.label) == body.label,
                col(AssetTag.color).is_distinct_from(body.color),
            )
            .values(color=body.color)
        )
        result = session.execute(update_stmt, execution_options={"synchronize_session": False})
        recolored_count = int(result.rowcount or 0)  # type: ignore[attr-defined]
        publish_and_persist(
            session,
            build_domain_event(
                verb="asset.tag.label_recolored",
                actor_id=actor_id,
                project_id=project_id,
                payload={
                    "label": body.label,
                    "color": body.color,
                    "recolored_count": recolored_count,
                },
            ),
        )
        session.commit()
    return TagLabelRecolorResponse(recolored_count=recolored_count)


__all__ = ["project_router"]
