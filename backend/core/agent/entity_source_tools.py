"""Agent-native source assignment and anchored fact extraction tools."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

from backend.core.agent.contracts import Tool
from backend.core.agent.permissions import ToolPreview
from backend.core.agent.provenance import emitter_from_invocation, provenance_marker
from backend.modules.ontology.entity_source_links import (
    attach_entity_sources,
    create_source_extraction_job,
    entity_source_links,
    source_link_payload,
)

_ASSIGNMENT_SCHEMA = {
    "type": "object",
    "required": ["entity_id", "source_asset_kind", "source_asset_id"],
    "properties": {
        "entity_id": {"type": "string", "description": "Resolved ontology entity UUID."},
        "source_asset_kind": {
            "type": "string",
            "enum": ["document", "datatable"],
            "description": "A Lodge document or datatable source.",
        },
        "source_asset_id": {"type": "string", "description": "Durable source asset UUID."},
        "source_locator": {
            "type": "object",
            "description": (
                "Precise validated locator inside the source asset, such as a DataTable "
                "row_key/identity or Document chunk_id. Omit only when the whole Document applies."
            ),
        },
        "context": {
            "type": "object",
            "description": "Optional mapping context; never put raw source content here.",
        },
    },
}


def _verify_entity_source_write(session, project_id: uuid.UUID, auth_user: Any) -> None:
    if auth_user is None:
        raise ValueError("authenticated user context is required for ontology writes")
    from backend.core.authz.resolver import resolve_project_authz
    from backend.core.policies.project_policy import (
        ProjectPolicyOperation,
        enforce_project_policy,
    )

    authz = resolve_project_authz(session, project_id, auth_user)
    if authz is None or not authz.can("ontology.data.write"):
        raise ValueError("ontology data write capability is required")
    enforce_project_policy(
        session,
        project_id=project_id,
        operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        actor=auth_user,
    )


class AttachEntitySourcesTool(Tool):
    def __init__(self, session_factory, project_id: uuid.UUID, user_id: uuid.UUID, auth_user=None):
        self._session_factory = session_factory
        self._project_id = project_id
        self._user_id = user_id
        self._auth_user = auth_user

    def name(self) -> str:
        return "attach_entity_sources"

    def schema(self) -> dict[str, Any]:
        return {
            "name": self.name(),
            "description": (
                "Deterministically attach Documents or exact DataTable rows/chunks to "
                "already-resolved entities by UUID. This is the correct handoff after discovery "
                "and entity resolution: do not copy page text into entity properties. Set "
                "extract_facts=true to queue evidence-backed profile fact extraction from every "
                "attached source in the same call. Assignments are idempotent and branch-scoped."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "assignments": {
                        "type": "array",
                        "minItems": 1,
                        "maxItems": 1000,
                        "items": _ASSIGNMENT_SCHEMA,
                    },
                    "extract_facts": {
                        "type": "boolean",
                        "default": False,
                        "description": (
                            "Queue anchored fact extraction after attaching all sources."
                        ),
                    },
                },
                "required": ["assignments"],
            },
        }

    def search_hint(self) -> str | None:
        return "attach assign source urls table rows documents to resolved entity extract facts"

    def mutation_kind(self, tool_input: dict[str, Any]) -> str:
        return "ontology_write"

    def preview(self, tool_input: dict[str, Any]) -> ToolPreview:
        assignments = tool_input.get("assignments")
        count = len(assignments) if isinstance(assignments, list) else 0
        extract = bool(tool_input.get("extract_facts"))
        return ToolPreview(
            summary=(
                f"Attach {count} source unit{'s' if count != 1 else ''} to resolved entities"
                + (" and queue fact extraction" if extract else "")
            ),
            subject="ontology:entity-sources",
            details=[("assignments", str(count)), ("extract facts", "yes" if extract else "no")],
            reversible=False,
        )

    async def execute(self, tool_input: dict[str, Any]) -> Any:
        try:
            return await asyncio.to_thread(self._run, tool_input)
        except Exception as exc:  # noqa: BLE001 - return actionable tool failure
            return {"ok": False, "error": str(exc)}

    def _run(self, tool_input: dict[str, Any]) -> dict[str, Any]:
        from backend.models.projects.projects import get_project_tenant_id

        assignments = tool_input.get("assignments")
        if not isinstance(assignments, list):
            raise ValueError("assignments must be a non-empty list")
        with self._session_factory() as session:
            _verify_entity_source_write(session, self._project_id, self._auth_user)
            tenant_id = get_project_tenant_id(session, self._project_id)
            links = attach_entity_sources(
                session,
                project_id=self._project_id,
                assignments=assignments,
                tenant_id=tenant_id,
                emitter=emitter_from_invocation(
                    self._invocation_context,
                    fallback_user_id=self._user_id,
                ),
            )
            job = None
            job_created = False
            if tool_input.get("extract_facts"):
                job, job_created = create_source_extraction_job(
                    session,
                    project_id=self._project_id,
                    tenant_id=tenant_id,
                    started_by=self._user_id,
                    links=links,
                )
            link_payloads = [source_link_payload(link) for link in links]
            job_id = job.id if job is not None else None
            job_status = job.status if job is not None else None
            session.commit()
        if job_id is not None and job_created:
            from backend.workers.entity_source_extraction import (
                enqueue_entity_source_fact_extraction,
            )

            enqueue_entity_source_fact_extraction(job_id)
        result = {
            "ok": True,
            "source_links": link_payloads,
            "job_id": str(job_id) if job_id is not None else None,
            "job_status": job_status,
            "job_reused": job_id is not None and not job_created,
        }
        return provenance_marker(result, records=len(links))


class ExtractEntitySourceFactsTool(Tool):
    def __init__(self, session_factory, project_id: uuid.UUID, user_id: uuid.UUID, auth_user=None):
        self._session_factory = session_factory
        self._project_id = project_id
        self._user_id = user_id
        self._auth_user = auth_user

    def name(self) -> str:
        return "extract_entity_source_facts"

    def schema(self) -> dict[str, Any]:
        return {
            "name": self.name(),
            "description": (
                "Queue a cancellable worker job that extracts evidence-backed properties from "
                "existing entity source links. Identity is anchored to each link's resolved "
                "entity; the extractor does not resolve or recreate the primary subject."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "source_link_ids": {
                        "type": "array",
                        "minItems": 1,
                        "maxItems": 1000,
                        "items": {"type": "string"},
                    }
                },
                "required": ["source_link_ids"],
            },
        }

    def search_hint(self) -> str | None:
        return "extract enrich facts from attached linked entity sources"

    def mutation_kind(self, tool_input: dict[str, Any]) -> str:
        return "ontology_write"

    def preview(self, tool_input: dict[str, Any]) -> ToolPreview:
        values = tool_input.get("source_link_ids")
        count = len(values) if isinstance(values, list) else 0
        return ToolPreview(
            summary=(
                f"Queue fact extraction from {count} entity source link{'s' if count != 1 else ''}"
            ),
            subject="ontology:entity-source-extraction",
            details=[("source links", str(count))],
            reversible=False,
        )

    async def execute(self, tool_input: dict[str, Any]) -> Any:
        try:
            return await asyncio.to_thread(self._run, tool_input)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)}

    def _run(self, tool_input: dict[str, Any]) -> dict[str, Any]:
        from backend.models.projects.projects import get_project_tenant_id

        raw_ids = tool_input.get("source_link_ids")
        if not isinstance(raw_ids, list) or not raw_ids:
            raise ValueError("source_link_ids must be a non-empty list")
        requested = list(dict.fromkeys(uuid.UUID(str(value)) for value in raw_ids))
        with self._session_factory() as session:
            _verify_entity_source_write(session, self._project_id, self._auth_user)
            links = entity_source_links(session, project_id=self._project_id, link_ids=requested)
            if {link.id for link in links} != set(requested):
                raise ValueError("one or more source links are unavailable in the active branch")
            job, created = create_source_extraction_job(
                session,
                project_id=self._project_id,
                tenant_id=get_project_tenant_id(session, self._project_id),
                started_by=self._user_id,
                links=links,
            )
            job_id = job.id
            job_status = job.status
            session.commit()
        from backend.workers.entity_source_extraction import enqueue_entity_source_fact_extraction

        if created:
            enqueue_entity_source_fact_extraction(job_id)
        return provenance_marker(
            {
                "ok": True,
                "job_id": str(job_id),
                "status": job_status,
                "source_link_count": len(links),
                "reused": not created,
            },
            records=len(links),
        )


__all__ = ["AttachEntitySourcesTool", "ExtractEntitySourceFactsTool"]
