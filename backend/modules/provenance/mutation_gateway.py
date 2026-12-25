"""Fail-closed provenance mutation gateway.

Callers that change protected asset content must create a
``ProvenanceOperation`` and bind it to the current database transaction
before the mutation flushes. Database triggers enforce the same contract
for direct SQL writes.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from typing import Any, Optional

from sqlalchemy import text
from sqlmodel import Session, col, delete

from backend.core.ontology.branch_scope import (
    current_project_branch_id,
    exact_branch_scope_clause,
)
from backend.models.assets.edges import (
    EMITTER_KIND_AGENT,
    EMITTER_KIND_SYSTEM,
    EMITTER_KIND_USER_DIRECT,
    EmitterEnvelope,
)
from backend.models.assets.provenance_operations import (
    AI_ORIGIN_CLASSES,
    KNOWN_NON_AI_ORIGIN_CLASSES,
    ORIGIN_AI_CREATED,
    ORIGIN_HUMAN_AUTHORED,
    ORIGIN_LEGACY_UNATTRIBUTED,
    AssetUnitProvenance,
    ProvenanceOperation,
)
from backend.modules.asset_locators import validate_asset_locator
from backend.modules.assets import AssetKind

PROVENANCE_OPERATION_SETTING = "lodge.provenance_operation_id"


class ProvenanceContractError(ValueError):
    """A provenance write contradicted the origin-class contract."""


# Which origin classes each emitter kind may assert. Built from the same
# frozensets the %AI scan buckets on, so the write contract and the metric
# cannot drift apart silently. The AI boundary is bidirectional by
# construction: only agent emitters may write AI classes, and agent
# emitters may write nothing else. System emitters may record
# ``human_authored`` because materialization daemons checkpoint
# human-typed collab content. ``ai_assisted_derived`` is deliberately
# unwritable: no producer exists yet, and the scan derives downstream-AI
# from lineage edges instead. Mirrored by the DB CHECK constraint
# (migration 0316) and pinned by the origin-class sacred contract test.
ALLOWED_ORIGIN_CLASSES_BY_EMITTER_KIND: dict[str, frozenset[str]] = {
    EMITTER_KIND_AGENT: AI_ORIGIN_CLASSES,
    EMITTER_KIND_USER_DIRECT: frozenset({ORIGIN_HUMAN_AUTHORED, ORIGIN_LEGACY_UNATTRIBUTED}),
    EMITTER_KIND_SYSTEM: KNOWN_NON_AI_ORIGIN_CLASSES | {ORIGIN_LEGACY_UNATTRIBUTED},
}

# Origin class assumed when a caller does not declare one. System
# emitters have no safe default (deterministic vs connector vs backfill
# is a real distinction) and must declare explicitly.
DEFAULT_ORIGIN_CLASS_BY_EMITTER_KIND: dict[str, str] = {
    EMITTER_KIND_AGENT: ORIGIN_AI_CREATED,
    EMITTER_KIND_USER_DIRECT: ORIGIN_HUMAN_AUTHORED,
}


def resolve_origin_class(emitter: EmitterEnvelope, origin_class: Optional[str]) -> str:
    """Derive or validate the origin class against the emitter envelope."""

    kind = emitter.emitter_kind
    allowed = ALLOWED_ORIGIN_CLASSES_BY_EMITTER_KIND.get(kind)
    if allowed is None:
        raise ProvenanceContractError(
            f"unknown emitter kind {kind!r}; use the EMITTER_KIND_* constants"
        )
    if kind != EMITTER_KIND_AGENT and (
        emitter.model_id is not None or emitter.conversation_id is not None
    ):
        raise ProvenanceContractError(
            f"emitter kind {kind!r} carries model/conversation context; "
            "AI-context writes must use an agent emitter"
        )
    if origin_class is None:
        derived = DEFAULT_ORIGIN_CLASS_BY_EMITTER_KIND.get(kind)
        if derived is None:
            raise ProvenanceContractError(
                f"{kind} emitters must declare an origin class explicitly "
                f"({', '.join(sorted(allowed))})"
            )
        return derived
    if origin_class not in allowed:
        raise ProvenanceContractError(
            f"origin class {origin_class!r} is not valid for emitter kind {kind!r}; "
            f"allowed: {sorted(allowed)}"
        )
    return origin_class


@dataclass(frozen=True)
class UnitCoverageWrite:
    unit_key: str
    locator: dict[str, Any]


@dataclass(frozen=True)
class SourceAssetRef:
    asset_kind: AssetKind
    asset_id: uuid.UUID
    locator: Optional[dict[str, Any]] = None

    def as_json(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "asset_kind": self.asset_kind.value,
            "asset_id": str(self.asset_id),
        }
        if self.locator is not None:
            payload["locator"] = self.locator
        return payload


def bind_provenance_operation_context(session: Session, operation_id: uuid.UUID) -> None:
    """Set the transaction-local provenance operation id used by DB guards."""

    session.execute(
        text("SELECT set_config(:setting, :operation_id, true)"),
        params={
            "setting": PROVENANCE_OPERATION_SETTING,
            "operation_id": str(operation_id),
        },
    )


def create_provenance_operation(
    session: Session,
    *,
    target_kind: AssetKind,
    target_id: uuid.UUID,
    project_id: uuid.UUID,
    operation_type: str,
    emitter: EmitterEnvelope,
    origin_class: Optional[str] = None,
    tenant_id: Optional[uuid.UUID] = None,
    source_refs: Sequence[SourceAssetRef] = (),
    metadata_json: Optional[dict[str, Any]] = None,
) -> ProvenanceOperation:
    operation = ProvenanceOperation(
        tenant_id=tenant_id,
        project_id=project_id,
        asset_kind=target_kind.value,
        asset_id=target_id,
        operation_type=operation_type,
        origin_class=resolve_origin_class(emitter, origin_class),
        emitter_kind=emitter.emitter_kind,
        actor_user_id=emitter.user_id,
        model_id=emitter.model_id,
        conversation_id=emitter.conversation_id,
        tool_name=emitter.tool_name,
        run_id=emitter.run_id,
        source_refs=[ref.as_json() for ref in source_refs],
        metadata_json=metadata_json or {},
        project_branch_id=current_project_branch_id(),
    )
    session.add(operation)
    session.flush()
    bind_provenance_operation_context(session, operation.id)
    return operation


def replace_current_unit_provenance(
    session: Session,
    *,
    operation: ProvenanceOperation,
    units: Iterable[UnitCoverageWrite],
    source_ref: Optional[SourceAssetRef] = None,
    edge_id: Optional[uuid.UUID] = None,
) -> None:
    unit_rows = list(units)
    if not unit_rows:
        return
    unit_keys = [row.unit_key for row in unit_rows]
    session.exec(
        delete(AssetUnitProvenance).where(
            col(AssetUnitProvenance.tenant_id) == operation.tenant_id,
            col(AssetUnitProvenance.asset_kind) == operation.asset_kind,
            col(AssetUnitProvenance.asset_id) == operation.asset_id,
            col(AssetUnitProvenance.unit_key).in_(unit_keys),
            exact_branch_scope_clause(AssetUnitProvenance),
        )
    )
    for row in unit_rows:
        normalized_locator = validate_asset_locator(
            AssetKind(operation.asset_kind),
            row.locator,
            role="asset unit provenance locator",
        )
        session.add(
            AssetUnitProvenance(
                tenant_id=operation.tenant_id,
                project_id=operation.project_id,
                asset_kind=operation.asset_kind,
                asset_id=operation.asset_id,
                unit_key=row.unit_key,
                locator=normalized_locator or {},
                origin_class=operation.origin_class,
                operation_id=operation.id,
                edge_id=edge_id,
                source_asset_kind=source_ref.asset_kind.value if source_ref else None,
                source_asset_id=source_ref.asset_id if source_ref else None,
                source_locator=source_ref.locator if source_ref else None,
                project_branch_id=operation.project_branch_id,
            )
        )

    if operation.conversation_id is not None and operation.asset_kind in {
        "file",
        "document",
        "datatable",
        "document_workspace",
    }:
        from backend.models.projects.projects import Project
        from backend.modules.managed_pipelines.runtime.artifact_access import (
            protect_conversation_artifact,
        )

        session.flush()
        project = session.get(Project, operation.project_id)
        if project is None:
            raise ProvenanceContractError("The content write's project is unavailable")
        protect_conversation_artifact(
            session,
            project,
            operation.conversation_id,
            operation.asset_kind,
            operation.asset_id,
            written=True,
        )


def resolve_write_emitter(
    emitter: Optional[EmitterEnvelope],
    *,
    actor_id: Optional[uuid.UUID],
    tool_name: str,
) -> EmitterEnvelope:
    """Resolve the envelope for a guarded asset write.

    Callers acting for an agent must pass their own envelope (built via
    ``emitter_from_invocation``), and system paths acting on behalf of a
    user must pass an explicit system envelope; inferring from
    ``actor_id`` alone would misrecord those writes as user-direct.
    """

    if emitter is None:
        return EmitterEnvelope(
            emitter_kind=EMITTER_KIND_USER_DIRECT if actor_id is not None else EMITTER_KIND_SYSTEM,
            user_id=actor_id,
            tool_name=tool_name,
        )
    if emitter.tool_name is None:
        return replace(emitter, tool_name=tool_name)
    return emitter


def record_asset_state_write(
    session: Session,
    *,
    target_kind: AssetKind,
    target_id: uuid.UUID,
    project_id: uuid.UUID,
    tenant_id: Optional[uuid.UUID],
    actor_id: Optional[uuid.UUID],
    operation_type: str,
    tool_name: str,
    unit_key: str,
    locator: dict[str, Any],
    origin_class: Optional[str] = None,
    emitter: Optional[EmitterEnvelope] = None,
    metadata_json: Optional[dict[str, Any]] = None,
) -> ProvenanceOperation:
    """Bind a guarded whole-asset/state write to the current transaction."""

    operation = create_provenance_operation(
        session,
        target_kind=target_kind,
        target_id=target_id,
        project_id=project_id,
        operation_type=operation_type,
        origin_class=origin_class,
        emitter=resolve_write_emitter(emitter, actor_id=actor_id, tool_name=tool_name),
        tenant_id=tenant_id,
        metadata_json=metadata_json,
    )
    replace_current_unit_provenance(
        session,
        operation=operation,
        units=[UnitCoverageWrite(unit_key=unit_key, locator=locator)],
    )
    return operation


def record_asset_state_unit_writes(
    session: Session,
    *,
    target_kind: AssetKind,
    target_id: uuid.UUID,
    project_id: uuid.UUID,
    tenant_id: Optional[uuid.UUID],
    actor_id: Optional[uuid.UUID],
    operation_type: str,
    tool_name: str,
    units: Iterable[UnitCoverageWrite],
    origin_class: Optional[str] = None,
    emitter: Optional[EmitterEnvelope] = None,
    metadata_json: Optional[dict[str, Any]] = None,
) -> ProvenanceOperation:
    """Bind a guarded state write that touches one or more located units."""

    operation = create_provenance_operation(
        session,
        target_kind=target_kind,
        target_id=target_id,
        project_id=project_id,
        operation_type=operation_type,
        origin_class=origin_class,
        emitter=resolve_write_emitter(emitter, actor_id=actor_id, tool_name=tool_name),
        tenant_id=tenant_id,
        metadata_json=metadata_json,
    )
    replace_current_unit_provenance(
        session,
        operation=operation,
        units=units,
    )
    return operation


def document_text_units(text_value: str) -> list[UnitCoverageWrite]:
    """Return deterministic paragraph coverage for document materialized text."""

    units: list[UnitCoverageWrite] = []
    offset = 0
    for index, raw in enumerate(text_value.split("\n\n")):
        content = raw.strip()
        start = text_value.find(raw, offset)
        if start < 0:
            start = offset
        end = start + len(raw)
        offset = end + 2
        if not content:
            continue
        units.append(
            UnitCoverageWrite(
                unit_key=f"paragraph:{index}:{start}:{end}",
                locator={
                    "workspace_path": "document",
                    "paragraph_id": index,
                    "start_offset": start,
                    "end_offset": end,
                },
            )
        )
    if not units:
        units.append(
            UnitCoverageWrite(
                unit_key="document:empty",
                locator={"workspace_path": "document"},
            )
        )
    return units


PROVENANCE_GUARD_SQL = """
CREATE OR REPLACE FUNCTION lodge_require_provenance_operation()
RETURNS trigger AS $$
DECLARE
    operation_id_text text;
    target_asset_id uuid;
    op_record asset_provenance_operations%ROWTYPE;
BEGIN
    operation_id_text := current_setting('lodge.provenance_operation_id', true);
    IF operation_id_text IS NULL OR operation_id_text = '' THEN
        RAISE EXCEPTION 'missing provenance operation for %.%', TG_TABLE_SCHEMA, TG_TABLE_NAME
            USING ERRCODE = '23514';
    END IF;

    target_asset_id := (to_jsonb(NEW)->>TG_ARGV[1])::uuid;
    SELECT * INTO op_record
    FROM asset_provenance_operations
    WHERE id = operation_id_text::uuid;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'provenance operation % does not exist', operation_id_text
            USING ERRCODE = '23514';
    END IF;

    IF op_record.asset_kind <> TG_ARGV[0] OR op_record.asset_id <> target_asset_id THEN
        RAISE EXCEPTION 'provenance operation % does not match %.%', operation_id_text,
            TG_TABLE_SCHEMA, TG_TABLE_NAME
            USING ERRCODE = '23514';
    END IF;

    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
"""


DOCUMENT_WORKSPACE_GUARD_SQL = """
DROP TRIGGER IF EXISTS trg_document_workspaces_provenance_guard ON document_workspaces;
CREATE TRIGGER trg_document_workspaces_provenance_guard
BEFORE UPDATE OF materialized_text, legacy_blocknote_json, settings_json, blob_key, blob_etag,
    format, size_bytes
ON document_workspaces
FOR EACH ROW
EXECUTE FUNCTION lodge_require_provenance_operation('document_workspace', 'id');
"""

PROTECTED_ASSET_GUARD_SQL = """
DROP TRIGGER IF EXISTS trg_spreadsheet_workspaces_provenance_guard ON spreadsheet_workspaces;
CREATE TRIGGER trg_spreadsheet_workspaces_provenance_guard
BEFORE UPDATE OF state_json
ON spreadsheet_workspaces
FOR EACH ROW
EXECUTE FUNCTION lodge_require_provenance_operation('spreadsheet_workspace', 'id');

DROP TRIGGER IF EXISTS trg_network_workspaces_provenance_guard ON network_workspaces;
CREATE TRIGGER trg_network_workspaces_provenance_guard
BEFORE UPDATE OF settings_json
ON network_workspaces
FOR EACH ROW
EXECUTE FUNCTION lodge_require_provenance_operation('network_workspace', 'id');

DROP TRIGGER IF EXISTS trg_ontology_workspaces_provenance_guard ON ontology_workspaces;
CREATE TRIGGER trg_ontology_workspaces_provenance_guard
BEFORE UPDATE OF settings_json
ON ontology_workspaces
FOR EACH ROW
EXECUTE FUNCTION lodge_require_provenance_operation('ontology_workspace', 'id');

DROP TRIGGER IF EXISTS trg_transforms_provenance_guard ON transforms;
CREATE TRIGGER trg_transforms_provenance_guard
BEFORE UPDATE OF source_code, operation_kind, operation_config, inputs
ON transforms
FOR EACH ROW
EXECUTE FUNCTION lodge_require_provenance_operation('transform', 'id');
"""


def install_protected_asset_provenance_guards(session: Session) -> None:
    session.execute(text(PROVENANCE_GUARD_SQL))
    session.execute(text(DOCUMENT_WORKSPACE_GUARD_SQL))
    session.execute(text(PROTECTED_ASSET_GUARD_SQL))


def install_document_workspace_provenance_guard(session: Session) -> None:
    install_protected_asset_provenance_guards(session)
