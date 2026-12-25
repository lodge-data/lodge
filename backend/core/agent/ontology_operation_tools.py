"""Agent tools for governed ontology operation runs.

Both tools here declare ``mutation_kind() == "ontology_operation"``, which
opts them into the agent loop's provenance gate: a successful mutation
result MUST carry a ``_provenance`` marker backed by recorded lineage or
the loop rejects the write. The propose tool satisfies the gate by
recording ``evidence_for`` citation edges from the agent-supplied
``source_refs`` to the created operation run plus a conversation
``agent_action`` edge; the control tool records the conversation
``agent_action`` edge for the approve/cancel/execute transition it
applied. Evidence is validated BEFORE the run is created because
``create_operation_run`` fans out approval notifications immediately —
an unproveable proposal must be refused up front, not rolled back after.
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

from backend.core.agent._citation_refs import ASSET_REFS_SCHEMA, parse_asset_refs
from backend.core.agent.agent_disclosure import agent_hidden_ids
from backend.core.agent.contracts import Tool
from backend.core.agent.goal_wait_kinds import WAIT_KIND_OPERATION_RUN
from backend.core.agent.ontology_operation_catalog import (
    OperationCatalog,
    load_operation_catalog,
    operation_catalog_text,
)
from backend.core.agent.permissions import ToolPreview
from backend.core.agent.provenance import (
    provenance_marker,
    record_agent_action,
    record_asset_ref_citations,
)
from backend.core.agent.tool_previews import ontology_operation_preview
from backend.core.authz.capabilities import Capability
from backend.core.authz.resolver import resolve_project_authz
from backend.models.knowledge.ontology_operation_vocabulary import REVIEW_PENDING_RUN_STATUSES

#: Citation verb recorded for proposal evidence: "this retrieved asset
#: backs the proposed operation".
SOURCE_REFS_EDGE_TYPE = "evidence_for"

#: Paging bounds for the control tool's ``list`` action. Enumeration is a
#: read the agent runs to find a blocking run, not a bulk export, so the
#: page stays small enough to land in a tool result without truncation.
_LIST_DEFAULT_LIMIT = 50
_LIST_MAX_LIMIT = 200

#: One canonical example of the evidence shape, reused by the schema
#: description and every rejection message so the agent always sees the
#: exact payload to send.
SOURCE_REFS_EXAMPLE = '[{"kind": "entity", "id": "<uuid of an asset you retrieved this run>"}]'

MISSING_SOURCE_REFS_ERROR = (
    "propose_ontology_operation requires source_refs: evidence citations "
    "naming assets you actually retrieved this run (query_ontology "
    "entities, documents, datatables, files). Each ref is "
    '{"kind": "<asset kind>", "id": "<asset uuid>"} plus optional '
    '"edge_type" (citation verb, default "evidence_for") and "locator" '
    f"(sub-asset position). Example: {SOURCE_REFS_EXAMPLE}. "
    "No operation run was created."
)

UNRESOLVED_SOURCE_REFS_ERROR = (
    "propose_ontology_operation could not resolve any source_refs entry to "
    "a real asset in this project. Cite the exact kind and id of assets "
    f"you retrieved this run, for example {SOURCE_REFS_EXAMPLE}. "
    "No operation run was created."
)


def _missing_context_error(tool_name: str) -> str:
    return (
        f"{tool_name} ran without an agent conversation context, so the "
        "mutation cannot be recorded as provenance. No change was made."
    )


def _refs_resolve_in_project(
    session: Any,
    refs: list[Any],
    *,
    project_id: uuid.UUID,
) -> bool:
    """True when at least one parsed evidence ref resolves inside the project.

    Pre-flight mirror of the project filter ``record_citations`` applies
    later. Needed because run creation has immediate side effects
    (approval-notification fan-out), so unproveable evidence must be
    refused before the run exists. Non-project-scoped kinds pass through,
    matching the authoritative filter's posture; the authoritative filter
    still decides which individual refs become citation edges.
    """
    from backend.modules.assets import get_kind

    for ref in refs:
        info = get_kind(ref.kind)
        if not info.is_project_scoped:
            return True
        asset = session.get(info.model_loader(), ref.id)
        if asset is not None and getattr(asset, "project_id", None) == project_id:
            return True
    return False


class ProposeOntologyOperationTool(Tool):
    """Create an operation run draft/proposal against ontology objects."""

    def __init__(
        self,
        session_factory,
        project_id: uuid.UUID,
        *,
        user_id: uuid.UUID | None = None,
        auth_user: Any | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._project_id = project_id
        self._user_id = user_id
        self._auth_user = auth_user
        self._catalog: OperationCatalog | None = None

    def name(self) -> str:
        return "propose_ontology_operation"

    def search_hint(self) -> str | None:
        # The words operators use for a governed change, none of which appear
        # in "ontology operation". Tool search ranks on this text.
        return (
            "propose suggest recommend request submit a change, replacement, update, "
            "correction, invalidation, retirement, or flag on a project record for "
            "review and approval; governed change request; file a proposal"
        )

    def delegation_capabilities(self) -> frozenset[str] | None:
        # A proposal only creates a pending run; its authority is the same
        # capability the REST propose route requires.
        return frozenset({Capability.OPERATION_RUN_PROPOSE.value})

    def _operation_catalog(self) -> OperationCatalog:
        # schema() is read by registration, tool search indexing, and every
        # manifest build; the catalog is read once per registry.
        if self._catalog is None:
            self._catalog = load_operation_catalog(
                self._session_factory,
                self._project_id,
                self._auth_user or self._user_id or "",
            )
        return self._catalog

    def schema(self) -> dict:
        catalog_text = operation_catalog_text(self._operation_catalog())
        return {
            "name": self.name(),
            "description": (
                "File a governed change to a project record as a proposal: propose, "
                "suggest, replace, correct, invalidate, retire, or flag a record through "
                "one of the project's operation types. The proposal is an auditable "
                "operation run; when its policy requires approval it waits for a "
                "reviewer and takes effect only after approval. Use it instead of "
                "writing a proposed change only in chat or into a table. Find the "
                "target record with query_ontology (include_operations=true lists the "
                "operations a record accepts in its current state). Requires "
                "source_refs citing the evidence you read; proposals without "
                "resolvable evidence are rejected by the agent provenance contract."
                + (f" {catalog_text}" if catalog_text else "")
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "operation_type_id": {
                        "type": "string",
                        "description": (
                            "Ontology operation type to instantiate: its UUID or its "
                            "registered operation name (e.g. draft_outreach_email). "
                            "Unknown names are rejected, with the project's registered "
                            "operation names when you may read operation types."
                        ),
                    },
                    "target_entity_id": {
                        "type": "string",
                        "description": (
                            "Id of the ontology record the operation acts on. It must be "
                            "a record of the operation type's target record type, which "
                            "can differ from the record being discussed (an operation "
                            "that proposes a new item may target the record that owns "
                            "it). Take the id from query_ontology."
                        ),
                    },
                    "parameters": {
                        "type": "object",
                        "description": "Operation parameters matching the type schema.",
                    },
                    "source_refs": {
                        **ASSET_REFS_SCHEMA,
                        "minItems": 1,
                        "description": (
                            "Required evidence citations backing this proposal. "
                            "Same shape as asset_refs on other tools: each ref is "
                            '{"kind": "<AssetKind string, e.g. entity|document|'
                            'datatable|file>", "id": "<source asset UUID>"} with '
                            'optional "edge_type" (citation verb, default '
                            '"evidence_for") and "locator" (sub-asset position '
                            "dict). Every ref must name an asset that exists in "
                            "this project and that you actually retrieved this "
                            "run (query_ontology results, search hits, document "
                            f"chunks). Example: {SOURCE_REFS_EXAMPLE}"
                        ),
                    },
                    "rationale": {
                        "type": "string",
                        "description": (
                            "One sentence stating the DECISION that led here, in "
                            "operational terms -- what you identified and why this "
                            "action follows (e.g. 'Fr. Albero is the resolved "
                            "pastor with a verified email, so propose the outreach "
                            "send'). Shown to the operator as the 'why' when they "
                            "review the action."
                        ),
                    },
                },
                "required": ["operation_type_id", "target_entity_id", "source_refs"],
            },
        }

    def mutation_kind(self, tool_input: dict[str, Any]) -> str:
        return "ontology_operation"

    def _execute_sync(self, tool_input: dict[str, Any]) -> dict[str, Any]:
        from backend.models.knowledge.entities import Entity
        from backend.modules.assets import AssetKind
        from backend.modules.lineage.service import UnknownCitationEdgeTypeError
        from backend.modules.ontology.operations import (
            OperationPolicyError,
            OperationValidationError,
            create_operation_run,
        )

        raw_operation_type = tool_input.get("operation_type_id")
        target_entity_id = _uuid_input(tool_input.get("target_entity_id"), "target_entity_id")
        raw_parameters = tool_input.get("parameters")
        parameters = raw_parameters if isinstance(raw_parameters, dict) else {}
        raw_source_refs = tool_input.get("source_refs")
        source_refs = raw_source_refs if isinstance(raw_source_refs, list) else []
        parsed_refs = parse_asset_refs(source_refs, default_edge_type=SOURCE_REFS_EDGE_TYPE)
        if not parsed_refs:
            return {"ok": False, "error": MISSING_SOURCE_REFS_ERROR}
        context = self._invocation_context
        if context is None or context.conversation_id is None:
            return {"ok": False, "error": _missing_context_error(self.name())}

        with self._session_factory() as session:
            # Resolve capabilities once, instead of narrowing the resolver's set
            # down to a role name and widening it straight back out again. That
            # round trip is lossless only while nothing but built-in roles can be
            # granted: a custom role holding part of a grade would come back as
            # the weaker role, or as nothing at all.
            authz = resolve_project_authz(
                session,
                self._project_id,
                self._auth_user or self._user_id or "",
            )
            caller_capabilities = authz.capabilities if authz is not None else frozenset()
            if authz is None:
                return {"ok": False, "error": "project access denied"}
            if Capability.OPERATION_RUN_PROPOSE.value not in caller_capabilities:
                return {
                    "ok": False,
                    "error": (
                        "Proposing an operation requires the "
                        f"{Capability.OPERATION_RUN_PROPOSE.value} capability, which this "
                        "user does not hold. No operation run was created."
                    ),
                }
            try:
                operation_type = _resolve_operation_type(
                    session,
                    project_id=self._project_id,
                    value=raw_operation_type,
                    list_available=(Capability.OPERATION_TYPE_READ.value in caller_capabilities),
                )
            except ValueError as exc:
                return {"ok": False, "error": str(exc)}
            target = session.get(Entity, target_entity_id)
            if (
                operation_type is None
                or target is None
                or operation_type.project_id != self._project_id
                or target.project_id != self._project_id
                or agent_hidden_ids(session, self._project_id, AssetKind.ENTITY, [target.id])
            ):
                return {"ok": False, "error": "operation type or target not found"}
            if not _refs_resolve_in_project(session, parsed_refs, project_id=self._project_id):
                return {"ok": False, "error": UNRESOLVED_SOURCE_REFS_ERROR}
            try:
                run = create_operation_run(
                    session,
                    operation_type=operation_type,
                    target_entity=target,
                    parameters=parameters,
                    source_refs=source_refs,
                    actor_id=self._user_id,
                    proposed_by_kind="agent",
                    caller_capabilities=caller_capabilities,
                    rationale=(str(tool_input.get("rationale") or "").strip() or None),
                )
            except (OperationPolicyError, OperationValidationError) as exc:
                return {"ok": False, "error": str(exc)}
            try:
                citation_records = record_asset_ref_citations(
                    session,
                    raw_asset_refs=source_refs,
                    default_edge_type=SOURCE_REFS_EDGE_TYPE,
                    target_kind=AssetKind.ONTOLOGY_OPERATION,
                    target_id=run.id,
                    target_locator=None,
                    context=context,
                    tenant_id=run.tenant_id,
                    user_id=self._user_id,
                    expected_project_id=self._project_id,
                )
            except UnknownCitationEdgeTypeError as exc:
                session.rollback()
                return {
                    "ok": False,
                    "error": (
                        f"source_refs edge_type rejected: {exc}. No operation run was created."
                    ),
                }
            if citation_records == 0:
                # The pre-flight resolved at least one ref, but the
                # authoritative citation filter recorded nothing (asset
                # vanished mid-call). The provenance bar is recorded
                # evidence, so discard the run rather than commit an
                # unproveable write.
                session.rollback()
                return {"ok": False, "error": UNRESOLVED_SOURCE_REFS_ERROR}
            action_recorded = record_agent_action(
                session,
                context=context,
                target_kind=AssetKind.ONTOLOGY_OPERATION,
                target_id=run.id,
                action="propose_operation",
                tenant_id=run.tenant_id,
                user_id=self._user_id,
                origin_class="ai_direct",
                mark_type="content",
                traceability="exact",
                extra={
                    "operation_type_id": str(operation_type.id),
                    "status": run.status,
                },
            )
            session.commit()
            session.refresh(run)
            return provenance_marker(
                {"ok": True, "operation_run": _run_payload(run), **_review_wait_hint(run)},
                records=citation_records + (1 if action_recorded else 0),
            )

    async def execute(self, tool_input: dict) -> Any:
        return await asyncio.to_thread(self._execute_sync, tool_input)

    def preview(self, tool_input: dict[str, Any]) -> ToolPreview | None:
        operation_name = None
        target_name = None
        with self._session_factory() as session:
            from backend.models.knowledge.entities import Entity

            if (
                resolve_project_authz(
                    session,
                    self._project_id,
                    self._auth_user or self._user_id or "",
                )
                is not None
            ):
                try:
                    operation_type = _resolve_operation_type(
                        session,
                        project_id=self._project_id,
                        value=tool_input.get("operation_type_id"),
                        # The preview discards the error text.
                        list_available=False,
                    )
                except ValueError:
                    operation_type = None
                try:
                    target_id = _uuid_input(tool_input.get("target_entity_id"), "target_entity_id")
                except ValueError:
                    target_id = None
                target = session.get(Entity, target_id) if target_id is not None else None
                if operation_type is not None and operation_type.project_id == self._project_id:
                    operation_name = operation_type.display_name
                if target is not None and target.project_id == self._project_id:
                    target_name = target.canonical_name
        return ontology_operation_preview(
            tool_input,
            operation_display_name=operation_name,
            target_display_name=target_name,
        )


def _uuid_input(value: Any, field_name: str) -> uuid.UUID:
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field_name} must be a UUID") from exc


def _resolve_operation_type(
    session: Any, *, project_id: uuid.UUID, value: Any, list_available: bool
) -> Any:
    """Resolve operation_type_id input to a definition row.

    Accepts the UUID or the registered active operation NAME for the
    project - agents know names (draft_outreach_email) long before ids.
    Mirrors the workflow-generation resolver
    (``generation_validation._resolve_operation_type_name``). A UUID that
    does not exist returns None (the caller's not-found path); an unknown
    name raises ValueError, listing the project's registered names only when
    ``list_available`` (the caller holds ``operation.type.read``).
    """
    from sqlmodel import select

    from backend.models.knowledge.ontology_operations import (
        OntologyOperationTypeDefinition,
    )

    text = str(value or "").strip()
    try:
        return session.get(OntologyOperationTypeDefinition, uuid.UUID(text))
    except ValueError:
        pass
    row = session.exec(
        select(OntologyOperationTypeDefinition)
        .where(OntologyOperationTypeDefinition.project_id == project_id)
        .where(OntologyOperationTypeDefinition.name == text)
        .where(OntologyOperationTypeDefinition.status == "active")
    ).first()
    if row is None and not list_available:
        raise ValueError(
            f"operation_type_id {text!r} is neither a UUID nor a registered "
            "operation name. Listing the registered names requires "
            "operation.type.read. No operation run was created."
        )
    if row is None:
        available = session.exec(
            select(OntologyOperationTypeDefinition.name)
            .where(OntologyOperationTypeDefinition.project_id == project_id)
            .where(OntologyOperationTypeDefinition.status == "active")
        ).all()
        names = ", ".join(sorted(str(name) for name in available)) or "none"
        raise ValueError(
            f"operation_type_id {text!r} is neither a UUID nor a registered "
            f"operation name (available: {names}). No operation run was created."
        )
    return row


def _review_wait_hint(run: Any) -> dict[str, str]:
    """Tell the agent to sleep on a person's decision instead of re-reading it."""
    if run.status not in REVIEW_PENDING_RUN_STATUSES:
        return {}
    return {
        "next_step": (
            "A person has to decide this in Needs your OK. Tell them what to approve and "
            "do any other work that does not depend on it. With an active goal and nothing "
            "else to do, call await_background_work with "
            f"work_kind={WAIT_KIND_OPERATION_RUN}, work_id={run.id} and timeout_minutes=1440: "
            "you are resumed when it is decided. Do not check its status again while it waits."
        )
    }


def _run_payload(run: Any) -> dict[str, Any]:
    return {
        "id": str(run.id),
        "project_id": str(run.project_id),
        "operation_type_id": str(run.operation_type_id),
        "target_entity_id": str(run.target_entity_id),
        "target_entity_ids": run.target_entity_ids,
        "status": run.status,
        "parameters": run.parameters,
        "policy_decision": run.policy_decision,
        "result": run.result,
        "error": run.error,
        "source_refs": run.source_refs,
        "proposed_by": str(run.proposed_by) if run.proposed_by is not None else None,
        "proposed_by_kind": run.proposed_by_kind,
        "approved_by": str(run.approved_by) if run.approved_by is not None else None,
        "approved_at": run.approved_at.isoformat() if run.approved_at else None,
        "executed_by": str(run.executed_by) if run.executed_by is not None else None,
        "executed_at": run.executed_at.isoformat() if run.executed_at else None,
        "cancel_requested_at": (
            run.cancel_requested_at.isoformat() if run.cancel_requested_at else None
        ),
        "managed_pipeline_run_id": (
            str(run.managed_pipeline_run_id) if run.managed_pipeline_run_id else None
        ),
        "managed_pipeline_run_node_id": (
            str(run.managed_pipeline_run_node_id) if run.managed_pipeline_run_node_id else None
        ),
        # Which checkout owns the run. The list action crosses branches, so
        # without this an operator cannot tell why a run is absent from their
        # queue -- which is the whole reason a stale run went unnoticed.
        "project_branch_id": str(run.project_branch_id) if run.project_branch_id else None,
        "created_at": run.created_at.isoformat(),
        "updated_at": run.updated_at.isoformat(),
    }
