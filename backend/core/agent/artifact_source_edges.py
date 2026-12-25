"""Lineage edges from agent-delivered artifacts to consulted sources."""

from __future__ import annotations

import logging
import uuid
from typing import Any

from backend.core.agent._source_refs import ref_key
from backend.models.assets.edges import EMITTER_KIND_AGENT, EmitterEnvelope
from backend.models.communications.conversations import Conversation
from backend.modules.asset_locators import validate_asset_locator
from backend.modules.asset_locators.validation_common import LocatorValidationError
from backend.modules.assets import AssetKind, get_kind
from backend.modules.lineage.service.edges import record_edge

logger = logging.getLogger(__name__)


def record_artifact_source_edges(
    session,
    *,
    project_id: uuid.UUID,
    conversation_id: uuid.UUID,
    user_id: uuid.UUID,
    model_id: str | None,
    artifacts: list[dict[str, Any]],
    source_refs: list[dict[str, Any]],
    claim_citations: list[dict[str, Any]] | None = None,
    refs_truncated: bool = False,
) -> int:
    """Link a delivered artifact to every source the run consulted."""
    from backend.models.projects.projects import Project

    project = session.get(Project, project_id)
    if project is None:
        raise ValueError("project not found for artifact source lineage")
    tenant_id = project.tenant_id
    if session.get(Conversation, conversation_id) is None:
        raise ValueError("conversation not found for artifact source lineage")

    cited_keys: set[tuple[str, str, str]] = set()
    for claim in claim_citations or []:
        for source in claim.get("sources") or []:
            if isinstance(source, dict):
                cited_keys.add(ref_key(source))

    artifact_ids = {
        str(artifact.get("asset_id")) for artifact in artifacts if artifact.get("asset_id")
    }
    emitter = EmitterEnvelope(
        emitter_kind=EMITTER_KIND_AGENT,
        user_id=user_id,
        model_id=model_id,
        conversation_id=conversation_id,
        tool_name="run_python",
        extra={"surface": "agent_artifact_source"},
    )
    records = 0
    for artifact in artifacts:
        artifact_id = artifact.get("asset_id")
        if not artifact_id:
            continue
        try:
            downstream_kind = AssetKind(str(artifact.get("asset_kind") or "file"))
            downstream_id = uuid.UUID(str(artifact_id))
        except ValueError:
            continue
        _require_asset_in_project(
            session,
            kind=downstream_kind,
            asset_id=downstream_id,
            project_id=project_id,
            role="artifact source downstream asset",
        )
        records += _record_source_edges_for_artifact(
            session,
            project_id=project_id,
            tenant_id=tenant_id,
            user_id=user_id,
            downstream_kind=downstream_kind,
            downstream_id=downstream_id,
            artifact_ids=artifact_ids,
            source_refs=source_refs,
            cited_keys=cited_keys,
            emitter=emitter,
            refs_truncated=refs_truncated,
        )
    if refs_truncated:
        logger.warning(
            "artifact source provenance truncated for conversation %s: ledger "
            "hit its safety cap; recorded edges are flagged provenance_truncated",
            conversation_id,
        )
    return records


def _record_source_edges_for_artifact(
    session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    user_id: uuid.UUID,
    downstream_kind: AssetKind,
    downstream_id: uuid.UUID,
    artifact_ids: set[str],
    source_refs: list[dict[str, Any]],
    cited_keys: set[tuple[str, str, str]],
    emitter: EmitterEnvelope,
    refs_truncated: bool,
) -> int:
    records = 0
    seen: set[tuple[str, str, str, str]] = set()
    for ref in source_refs:
        kind = str(ref.get("kind") or "")
        ref_id = str(ref.get("id") or "")
        if not kind or not ref_id:
            continue
        if ref_id in artifact_ids or kind == AssetKind.CONVERSATION.value:
            continue
        try:
            upstream_kind = AssetKind(kind)
            upstream_id = uuid.UUID(ref_id)
        except ValueError:
            continue
        _require_asset_in_project(
            session,
            kind=upstream_kind,
            asset_id=upstream_id,
            project_id=project_id,
            role="artifact source upstream asset",
        )
        cited = ref_key(ref) in cited_keys
        edge_type = str(ref.get("edge_type") or "cites") if cited else "derived_from"
        dedupe_key = (kind, ref_id, repr(ref.get("locator")), edge_type)
        if dedupe_key in seen:
            continue
        seen.add(dedupe_key)
        locator = _source_locator(upstream_kind, ref)
        edge_metadata = {
            "display_surface": "agent_artifact_source",
            "source_category": "cited" if cited else "consulted",
            "source_label": ref.get("label"),
            **({"provenance_truncated": True} if refs_truncated else {}),
        }
        record_edge(
            session,
            upstream_kind=upstream_kind,
            upstream_id=upstream_id,
            downstream_kind=downstream_kind,
            downstream_id=downstream_id,
            edge_type=edge_type,
            tenant_id=tenant_id,
            created_by=user_id,
            locator=locator,
            emitter=emitter,
            edge_metadata=edge_metadata,
        )
        records += 1
    return records


def _source_locator(kind: AssetKind, ref: dict[str, Any]) -> dict[str, Any] | None:
    raw = ref.get("locator")
    if not isinstance(raw, dict):
        return None
    try:
        return validate_asset_locator(kind, raw)
    except LocatorValidationError as exc:
        raise ValueError("invalid artifact source locator") from exc


def _require_asset_in_project(
    session,
    *,
    kind: AssetKind,
    asset_id: uuid.UUID,
    project_id: uuid.UUID,
    role: str,
) -> None:
    info = get_kind(kind)
    if not info.is_project_scoped:
        return
    row = session.get(info.model_loader(), asset_id)
    if row is None:
        raise ValueError(f"{role} not found")
    if getattr(row, "project_id", None) != project_id:
        raise ValueError(f"{role} project mismatch")
