"""Agent tool: check a document citation before reporting it."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

from backend.core.agent._source_refs import source_ref
from backend.core.agent.contracts import Tool


def _optional_int(tool_input: dict, key: str) -> int | None:
    value = tool_input.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{key} must be an integer")
    return value


class VerifyDocumentQuoteTool(Tool):
    """Verify that a quote appears verbatim on a cited page or chunk."""

    def __init__(
        self,
        session_factory,
        project_id: uuid.UUID,
        *,
        user_id: uuid.UUID | None,
        auth_user: Any = None,
    ) -> None:
        self._session_factory = session_factory
        self._project_id = project_id
        # The check reads document content for the conversation's user, so it
        # takes their content-read gates, not only project membership.
        self._principal = auth_user if auth_user is not None else user_id

    def name(self) -> str:
        return "verify_document_quote"

    def search_hint(self) -> str | None:
        return "check a citation quote against a document page"

    def requires_source_refs(self) -> bool:
        return True

    def is_read_only(self) -> bool:
        return True

    def schema(self) -> dict:
        return {
            "name": "verify_document_quote",
            "description": (
                "Check a citation before you report it: does this exact quote appear "
                "on the cited page (or chunk) of a project document? Matching ignores "
                "whitespace, curly versus straight quote marks, dash styles, ligatures "
                "and words hyphenated across a line break; words, numbers and case "
                "must match. Returns status 'verified' with offsets and the element it "
                "sits in, or 'mismatch' / 'page_not_found' / 'chunk_not_found' with "
                "found_on_pages listing the pages where the quote does occur. Fix or "
                "drop a citation that does not verify instead of reporting it."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "document_id": {
                        "type": "string",
                        "description": "The cited document's id",
                    },
                    "quote": {
                        "type": "string",
                        "description": "The exact words you are citing",
                    },
                    "page_number": {
                        "type": "integer",
                        "description": "The cited page (1-based). Give this or a chunk.",
                    },
                    "chunk_index": {
                        "type": "integer",
                        "description": "The cited chunk index, from search results",
                    },
                },
                "required": ["document_id", "quote"],
            },
        }

    def _execute_sync(self, tool_input: dict) -> Any:
        from backend.core.agent.agent_disclosure import agent_hidden_ids
        from backend.models.projects.projects import Project
        from backend.modules.assets.types import AssetKind
        from backend.modules.document_citations.access import (
            citable_document,
            principal_can_read_content,
        )
        from backend.modules.document_citations.verification import (
            CitationInputError,
            validate_quote,
            verify_document_quote,
        )

        try:
            document_id = uuid.UUID(str(tool_input.get("document_id")))
            page_number = _optional_int(tool_input, "page_number")
            chunk_index = _optional_int(tool_input, "chunk_index")
        except ValueError as exc:
            return {"error": str(exc)}
        if page_number is not None and chunk_index is not None:
            return {"error": "cite page_number or chunk_index, not both"}
        with self._session_factory() as session:
            if not principal_can_read_content(
                session, project_id=self._project_id, principal=self._principal
            ):
                return {"error": "You cannot read document content in this project"}
            project = session.get(Project, self._project_id)
            document = citable_document(
                session,
                document_id,
                project_id=self._project_id,
                tenant_id=project.tenant_id if project is not None else None,
            )
            if document is None or agent_hidden_ids(
                session, self._project_id, AssetKind.DOCUMENT, [document.id]
            ):
                return {"error": "Document not found"}
            try:
                verification = verify_document_quote(
                    session,
                    document=document,
                    quote=validate_quote(tool_input.get("quote")),
                    page_number=page_number,
                    chunk_index=chunk_index,
                )
            except CitationInputError as exc:
                return {"error": str(exc)}
            result = verification.as_dict()
            locator: dict[str, Any] = {}
            if verification.page_number is not None:
                locator["page_number"] = verification.page_number
            if verification.chunk_index is not None:
                locator["chunk_index"] = verification.chunk_index
            label = document.title or str(document.id)
            if verification.page_number is not None:
                label = f"{label} p. {verification.page_number}"
            result["document_title"] = document.title
            result["source_refs"] = [
                source_ref(
                    kind="document",
                    asset_id=document.id,
                    locator=locator if verification.verified else None,
                    label=label,
                    edge_type="quotes_from" if verification.verified else "cites",
                )
            ]
            return result

    async def execute(self, tool_input: dict) -> Any:
        return await asyncio.to_thread(self._execute_sync, tool_input)


__all__ = ["VerifyDocumentQuoteTool"]
