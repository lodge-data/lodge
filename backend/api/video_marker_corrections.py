"""Write a person's edit of a pipeline-placed marker back to its linked entity.

Which entity properties a step's markers correct is set on the step (see
``video_marker_steps``). Saving markers corrects those properties as the
person, through the same gates as editing the record by hand, in the same
transaction as the markers: either both land or neither does. An agent's
marker edits are not corrections.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from typing import Any

from fastapi import HTTPException
from sqlmodel import Session

from backend.api.ontology.entity_profile_writes import (
    EntityProfileUpdate,
    apply_entity_profile_update,
)
from backend.core.auth.base import AuthUser
from backend.models.video import VideoAnnotation, VideoWorkspace, VideoWorkspaceUpdate
from backend.modules.assets.video_annotation_links import placed_by
from backend.modules.assets.video_workspace_updates import save_workspace_update
from backend.modules.managed_pipelines.video_marker_steps import (
    CorrectionProperties,
    step_correction_properties,
)
from backend.modules.permissions.access_changes.service import deliver_audits


def marker_corrections(
    session: Session,
    project_id: uuid.UUID,
    stored: list[VideoAnnotation],
    saved: list[VideoAnnotation],
) -> dict[uuid.UUID, dict[str, Any]]:
    """The property values each linked entity takes from this save, by entity.

    A placed marker counts as corrected when a person moved it, relinked it or
    deleted it. Markers people added by hand were placed by no step and correct
    nothing.
    """

    after = {marker.id: marker for marker in saved}
    steps: dict[str, CorrectionProperties | None] = {}
    corrections: dict[uuid.UUID, dict[str, Any]] = defaultdict(dict)
    times_targets: dict[tuple[uuid.UUID, str], str] = {}
    for old in stored:
        step = placed_by(old)
        new = after.get(old.id)
        if step is None or (new is not None and _same_place(old, new)):
            continue
        if step not in steps:
            steps[step] = step_correction_properties(session, project_id, step)
        properties = steps[step]
        if properties is None:
            continue
        if new is not None and new.entity_id is not None:
            if properties.start:
                corrections[new.entity_id][properties.start] = new.start_seconds
            if properties.end and new.end_seconds is not None:
                corrections[new.entity_id][properties.end] = new.end_seconds
        if properties.times:
            for entity_id in (old.entity_id, new.entity_id if new else None):
                if entity_id is not None:
                    times_targets[(entity_id, step)] = properties.times
    times: dict[tuple[uuid.UUID, str], list[float]] = defaultdict(list)
    for marker in saved:
        step = placed_by(marker)
        if marker.entity_id is not None and step is not None:
            key = (marker.entity_id, step)
            if key in times_targets:
                times[key].append(marker.start_seconds)
    for (entity_id, step), name in times_targets.items():
        corrections[entity_id][name] = sorted(times[(entity_id, step)])
    return dict(corrections)


def save_with_marker_corrections(
    session: Session, row: VideoWorkspace, body: VideoWorkspaceUpdate, user: AuthUser
) -> None:
    """Save a person's workspace edit and the corrections its markers make, in one commit.

    A refused correction rolls back the marker save too and is reported with
    the properties it would have corrected.
    """

    stored = [VideoAnnotation.model_validate(item) for item in row.annotations_json or []]
    saved = save_workspace_update(session, row, body)
    audits: list[str] = []
    if saved is not None:
        for entity_id, values in marker_corrections(session, row.project_id, stored, saved).items():
            names = sorted(values)
            try:
                apply_entity_profile_update(
                    entity_id,
                    EntityProfileUpdate(properties=values, corrects=names),
                    user,
                    with_hints=False,
                    session=session,
                    deferred_audits=audits,
                )
            except HTTPException as exc:
                session.rollback()
                raise HTTPException(
                    status_code=exc.status_code,
                    detail=(
                        f"Saving these markers also corrects {', '.join(names)} on the record a "
                        f"moved marker links to, and that edit was refused: {exc.detail}"
                    ),
                ) from exc
    session.commit()
    deliver_audits(session, audits)


def _same_place(old: VideoAnnotation, new: VideoAnnotation) -> bool:
    return (old.start_seconds, old.end_seconds, old.entity_id) == (
        new.start_seconds,
        new.end_seconds,
        new.entity_id,
    )
