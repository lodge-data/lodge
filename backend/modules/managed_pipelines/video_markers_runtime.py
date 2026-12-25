"""Place incoming rows as markers on a video's timeline.

Models produce timed events. This step places them on a video's workspace
for review.

The step owns the markers it places: each run replaces the markers that carry
this step's source and leaves every other marker, including ones people added,
in place. It writes as the pipeline's actor through current policy, entity-link and
provenance gates. Approved intake may place its own markers on the actor's
own uploaded video without granting shared-content editing.
"""

from __future__ import annotations

import json
import math
import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Optional

from sqlmodel import Session

import backend.modules.managed_pipelines.graph.execution as _execution_graph
import backend.modules.managed_pipelines.runs.state as _run_state
from backend.core.auth.actors import parse_user_actor_id
from backend.core.auth.base import AuthUser
from backend.models.assets.edges import EMITTER_KIND_SYSTEM, EmitterEnvelope
from backend.models.assets.provenance_operations import ORIGIN_DETERMINISTIC_SYSTEM
from backend.models.pipelines.runs import ManagedPipelineRunNode
from backend.models.projects.projects import Project
from backend.models.video import VideoAnnotation
from backend.modules.assets import AssetKind
from backend.modules.assets.video_annotation_links import (
    annotation_exceeds_duration,
    denied_annotation_entity_ids,
)
from backend.modules.managed_pipelines.errors import ManagedPipelineValidationError
from backend.modules.managed_pipelines.model_step_common import actor_principal
from backend.modules.managed_pipelines.node_roles import VIDEO_MARKERS_ROLE
from backend.modules.managed_pipelines.property_writeback_lookup import (
    EntityMatch,
    entity_match_from_config,
    match_key,
)
from backend.modules.managed_pipelines.property_writeback_values import cell
from backend.modules.managed_pipelines.upstream_rows import upstream_output_rows
from backend.modules.managed_pipelines.video_marker_access import _entity_ids, _writable_workspace
from backend.modules.managed_pipelines.video_marker_steps import marker_source
from backend.modules.provenance.mutation_gateway import record_asset_state_write

TOOL_NAME = "managed_pipeline.video_markers"
#: A workspace holds at most this many markers (``VideoWorkspaceUpdate``).
MAX_WORKSPACE_MARKERS = 10_000
_LABEL_MAX = 240
_NOTE_MAX = 100_000
_ERROR_SAMPLE_CAP = 10
_PLACEHOLDER = re.compile(r"\{([^{}]+)\}")


@dataclass(frozen=True)
class VideoMarkerSettings:
    video_id: uuid.UUID
    label: str
    start_field: str
    end_field: str | None = None
    note: str = ""
    entity_type: str | None = None
    match: EntityMatch | None = None


@dataclass
class MarkerPlan:
    """The markers a run places, and what happened to every row."""

    markers: list[VideoAnnotation] = field(default_factory=list)
    #: The index of the row each marker came from, parallel to ``markers``.
    marker_rows: list[int] = field(default_factory=list)
    rows_without_time: int = 0
    row_errors: int = 0
    linked: int = 0
    unmatched: int = 0
    ambiguous: int = 0
    error_samples: list[dict[str, Any]] = field(default_factory=list)

    def reject(self, message: str, *, node_key: str, row_index: int) -> None:
        self.row_errors += 1
        if len(self.error_samples) < _ERROR_SAMPLE_CAP:
            self.error_samples.append(
                _run_state.build_error_sample(
                    message=message,
                    kind="ValueError",
                    where=f"node_key={node_key}",
                    row_index=row_index,
                )
            )


def settings_from_config(config: dict[str, Any]) -> VideoMarkerSettings:
    """The node's settings, or a validation error naming what is wrong."""

    label = str(config.get("label") or "").strip()
    start_field = str(config.get("start_field") or "").strip()
    raw_video = config.get("video_id")
    missing = [
        name
        for name, value in (("video_id", raw_video), ("label", label), ("start_field", start_field))
        if value in (None, "")
    ]
    if missing:
        raise ManagedPipelineValidationError(f"video_annotations needs config {', '.join(missing)}")
    try:
        video_id = uuid.UUID(str(raw_video))
    except ValueError as exc:
        raise ManagedPipelineValidationError("video_annotations video_id must be a UUID") from exc
    entity_type = str(config.get("entity_type") or "").strip() or None
    return VideoMarkerSettings(
        video_id=video_id,
        label=label,
        start_field=start_field,
        end_field=str(config.get("end_field") or "").strip() or None,
        note=str(config.get("note") or ""),
        entity_type=entity_type,
        match=(
            entity_match_from_config(config, step="video_annotations")
            if entity_type is not None
            else None
        ),
    )


def require_row_columns(settings: VideoMarkerSettings, rows: list[dict[str, Any]]) -> None:
    """Refuse a step whose configured columns no incoming row has.

    A misspelled column would otherwise place zero markers (or blank labels)
    and report success. Dotted paths read into nested values and cannot be
    checked against the row keys, so they are left to the per-row reads.
    """

    if not rows:
        return
    columns: set[str] = set()
    for row in rows:
        columns.update(row)
    named = [
        ("start_field", settings.start_field),
        ("end_field", settings.end_field),
        ("match_field", settings.match.match_field if settings.match else None),
        *(("label", name) for name in _PLACEHOLDER.findall(settings.label)),
        *(("note", name) for name in _PLACEHOLDER.findall(settings.note)),
    ]
    unknown = [
        f"{setting} names {name!r}"
        for setting, name in named
        if name and "." not in name and name not in columns
    ]
    if unknown:
        raise ManagedPipelineValidationError(
            "video_annotations: "
            + ", ".join(unknown)
            + f", which the incoming rows do not have (columns: {', '.join(sorted(columns))})"
        )


def plan_markers(
    settings: VideoMarkerSettings,
    rows: list[dict[str, Any]],
    *,
    workspace_id: uuid.UUID,
    source: str,
    duration_seconds: Optional[float],
    entity_ids: dict[str, uuid.UUID],
    ambiguous_keys: set[str],
    node_key: str,
) -> MarkerPlan:
    """Turn rows into markers. Pure: every read it needs is passed in.

    Marker ids derive from the workspace, the source, and the row's identity
    (its entity key when it names one, else its position), so a rerun over the
    same rows keeps the same ids and links into a marker survive it.
    """

    plan = MarkerPlan()
    used_ids: set[uuid.UUID] = set()
    for index, row in enumerate(rows):
        try:
            times = _times(cell(row, settings.start_field))
        except ValueError as exc:
            plan.reject(f"{settings.start_field}: {exc}", node_key=node_key, row_index=index)
            continue
        if not times:
            plan.rows_without_time += 1
            continue
        try:
            end = _seconds(cell(row, settings.end_field)) if settings.end_field else None
            if end is not None and len(times) > 1:
                raise ValueError(f"{settings.end_field} gives one end for {len(times)} start times")
            label = _rendered(settings.label, row).strip()
            if not label:
                raise ValueError("the marker label is empty for this row")
            if len(label) > _LABEL_MAX:
                raise ValueError(f"the marker label is longer than {_LABEL_MAX} characters")
            note = _rendered(settings.note, row)
            if len(note) > _NOTE_MAX:
                raise ValueError(f"the marker note is longer than {_NOTE_MAX} characters")
            for start in times:
                _require_in_range(start, end, duration_seconds)
        except ValueError as exc:
            plan.reject(str(exc), node_key=node_key, row_index=index)
            continue

        key = (
            match_key(cell(row, settings.match.match_field), settings.match.match_by)
            if settings.match
            else None
        )
        entity_id = entity_ids.get(key) if key else None
        if settings.match:
            if entity_id is not None:
                plan.linked += 1
            elif key in ambiguous_keys:
                plan.ambiguous += 1
            else:
                plan.unmatched += 1
        identity = key or f"row:{index}"
        for time_index, start in enumerate(times):
            marker_id = uuid.uuid5(workspace_id, f"{source}:{identity}:{time_index}")
            if marker_id in used_ids:
                # Two rows name the same entity: fall back to the row position.
                marker_id = uuid.uuid5(workspace_id, f"{source}:row:{index}:{time_index}")
            used_ids.add(marker_id)
            plan.markers.append(
                VideoAnnotation(
                    id=marker_id,
                    start_seconds=start,
                    end_seconds=end,
                    label=label,
                    note=note,
                    entity_id=entity_id,
                    source=source,
                    placed_by=source,
                )
            )
            plan.marker_rows.append(index)
    return plan


@dataclass(frozen=True)
class PublishedMarkers:
    workspace_id: uuid.UUID
    video_id: uuid.UUID
    counts: dict[str, int]
    error_samples: list[dict[str, Any]]


def publish_video_markers(
    session: Session,
    *,
    project: Project,
    settings: VideoMarkerSettings,
    rows: list[dict[str, Any]],
    user: AuthUser,
    source: str,
    node_key: str,
    run_id: Optional[uuid.UUID],
    run_node_id: Optional[uuid.UUID],
) -> PublishedMarkers:
    """Replace this step's markers on the video with the ones ``rows`` place.

    Runs as ``user`` (the pipeline actor's confined principal) in the
    caller's transaction.
    """

    require_row_columns(settings, rows)
    actor = parse_user_actor_id(user)
    emitter = EmitterEnvelope(
        emitter_kind=EMITTER_KIND_SYSTEM,
        user_id=actor,
        tool_name=TOOL_NAME,
        run_id=run_id,
    )
    video, workspace = _writable_workspace(
        session,
        project=project,
        video_id=settings.video_id,
        user=user,
        actor=actor,
        emitter=emitter,
        run_id=run_id,
        run_node_id=run_node_id,
    )
    entity_ids, ambiguous_keys = _entity_ids(session, project, settings, rows)
    plan = plan_markers(
        settings,
        rows,
        workspace_id=workspace.id,
        source=source,
        duration_seconds=video.duration_seconds,
        entity_ids=entity_ids,
        ambiguous_keys=ambiguous_keys,
        node_key=node_key,
    )
    link_denied = _unlink_unreadable_entities(session, project, plan, user)
    plan.linked -= link_denied

    existing = [VideoAnnotation.model_validate(item) for item in workspace.annotations_json or []]
    kept = [item for item in existing if item.source != source]
    # A marker this step placed and a person then edited lost its source and
    # is theirs now; the run leaves it as they left it instead of duplicating it.
    kept_ids = {item.id for item in kept}
    placed = [item for item in plan.markers if item.id not in kept_ids]
    combined = sorted([*kept, *placed], key=lambda item: (item.start_seconds, str(item.id)))
    if len(combined) > MAX_WORKSPACE_MARKERS:
        raise ManagedPipelineValidationError(
            f"video_annotations would leave {len(combined)} markers on the video. A video "
            f"holds at most {MAX_WORKSPACE_MARKERS}"
        )
    record_asset_state_write(
        session,
        target_kind=AssetKind.VIDEO_WORKSPACE,
        target_id=workspace.id,
        project_id=workspace.project_id,
        tenant_id=workspace.tenant_id,
        actor_id=actor,
        operation_type="pipeline_markers",
        tool_name=TOOL_NAME,
        unit_key="asset:whole",
        locator={"surface": "timeline"},
        origin_class=ORIGIN_DETERMINISTIC_SYSTEM,
        emitter=emitter,
        metadata_json={
            "run_node_id": str(run_node_id) if run_node_id else None,
            "node_key": node_key,
            "source": source,
        },
    )
    workspace.annotations_json = [item.model_dump(mode="json") for item in combined]
    session.add(workspace)
    session.flush()
    return PublishedMarkers(
        workspace_id=workspace.id,
        video_id=video.id,
        counts={
            "rows": len(rows),
            "markers": len(placed),
            "edited_by_people": len(plan.markers) - len(placed),
            "rows_without_time": plan.rows_without_time,
            "row_errors": plan.row_errors,
            "linked": plan.linked,
            "unmatched": plan.unmatched,
            "ambiguous": plan.ambiguous,
            "link_denied": link_denied,
            "replaced": len(existing) - len(kept),
            "kept": len(kept),
        },
        error_samples=plan.error_samples,
    )


def dispatch_video_markers_node(
    session: Session,
    *,
    project: Project,
    definition_node: _execution_graph.ExecutionNode,
    run_node: ManagedPipelineRunNode,
    run_nodes: dict[str, ManagedPipelineRunNode],
    actor_id: Optional[uuid.UUID],
    now: datetime,
) -> None:
    settings = settings_from_config(definition_node.config)
    rows = upstream_output_rows(
        session,
        project_id=run_node.project_id,
        tenant_id=run_node.tenant_id,
        definition_node=definition_node,
        run_nodes=run_nodes,
        roles=None,
    )
    _run_state.mark_node_running(run_node, now)
    session.add(run_node)
    session.flush()
    published = publish_video_markers(
        session,
        project=project,
        settings=settings,
        rows=rows,
        user=actor_principal(session, project, actor_id),
        source=marker_source(run_node.definition_id, run_node.node_key),
        node_key=run_node.node_key,
        run_id=run_node.run_id,
        run_node_id=run_node.id,
    )
    if published.error_samples:
        run_node.error_samples = published.error_samples
    _run_state.mark_node_succeeded(
        run_node,
        now=now,
        counts=published.counts,
        output_assets=[
            {
                "asset_kind": AssetKind.VIDEO_WORKSPACE.value,
                "asset_id": str(published.workspace_id),
                "role": VIDEO_MARKERS_ROLE,
                "video_id": str(published.video_id),
                "marker_count": published.counts["markers"],
            }
        ],
    )
    session.add(run_node)


def _unlink_unreadable_entities(
    session: Session, project: Project, plan: MarkerPlan, user: AuthUser
) -> int:
    """Drop links to entities the actor may not read; return how many rows lost one.

    The marker stays on the timeline. One bulk pass finds every denied entity.
    """

    entity_ids = {item.entity_id for item in plan.markers if item.entity_id is not None}
    denied = denied_annotation_entity_ids(session, project.id, entity_ids, user)
    rows_denied: set[int] = set()
    for item, row_index in zip(plan.markers, plan.marker_rows, strict=True):
        if item.entity_id in denied:
            item.entity_id = None
            rows_denied.add(row_index)
    return len(rows_denied)


def _rendered(template: str, row: dict[str, Any]) -> str:
    return _PLACEHOLDER.sub(lambda match: _text(cell(row, match.group(1).strip())), template)


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def _seconds(raw: Any) -> Optional[float]:
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return None
    if isinstance(raw, bool):
        raise ValueError(f"{raw!r} is not a time in seconds")
    try:
        value = float(raw.strip() if isinstance(raw, str) else raw)
    except (TypeError, ValueError):
        raise ValueError(f"{raw!r} is not a time in seconds") from None
    if not math.isfinite(value):
        raise ValueError(f"{raw!r} is not a finite time")
    return value


def _times(raw: Any) -> list[float]:
    """The start times a cell holds: none, one, or a list (also as JSON text)."""

    if isinstance(raw, str) and raw.strip().startswith("["):
        try:
            raw = json.loads(raw)
        except ValueError:
            raise ValueError(f"{raw!r} is not a list of times") from None
    if isinstance(raw, (list, tuple)):
        times = [_seconds(item) for item in raw]
        if any(item is None for item in times):
            raise ValueError("a list of times contains an empty value")
        return [item for item in times if item is not None]
    single = _seconds(raw)
    return [] if single is None else [single]


def _require_in_range(start: float, end: Optional[float], duration: Optional[float]) -> None:
    if start < 0 or (end is not None and end < 0):
        raise ValueError("a marker time is negative")
    if end is not None and end < start:
        raise ValueError("the marker ends before it starts")
    if duration is not None and annotation_exceeds_duration(start, end, duration):
        raise ValueError(f"a marker time is past the end of the video ({duration:g} s)")


__all__ = [
    "MAX_WORKSPACE_MARKERS",
    "MarkerPlan",
    "VideoMarkerSettings",
    "PublishedMarkers",
    "dispatch_video_markers_node",
    "marker_source",
    "plan_markers",
    "publish_video_markers",
    "require_row_columns",
    "settings_from_config",
]
