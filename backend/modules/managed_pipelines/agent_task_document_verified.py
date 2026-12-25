"""Completion gate: a document deliverable must have been render-verified.

The universal floor for a document deliverable is not "no leftover
placeholder strings" (a template-specific notion that means nothing for a
from-scratch report) — it is that the agent actually *rendered and looked
at* the document before declaring it done. An agent that authors a .docx
blind and self-certifies "complete" is exactly the failure this catches.

Mechanism: run_python's ``verify_document`` records each render-verify pass
in the session's ``data_provenance.json``. This gate requires every
delivered .docx to have a matching verification. Task-specific structure
(required sections, table floors, citations) remains the job of
``acceptance_criteria``; this is the floor beneath it.
"""

from __future__ import annotations

import os
import uuid

from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.modules.managed_pipelines.agent_task_artifact_coverage import (
    delivered_docx_artifacts,
)
from backend.modules.managed_pipelines.service import ManagedPipelineValidationError


def validate_document_verified(
    session: Session,
    *,
    project: Project,
    conversation_id: uuid.UUID,
    generated_assets: list[dict[str, object]],
    artifacts: list[tuple[str, bytes]] | None = None,
) -> None:
    """Fail the node when a delivered .docx was never render-verified.

    ``artifacts`` lets the gate pipeline fetch the delivered blobs once and
    share them across gates; ``None`` fetches here.
    """
    if artifacts is None:
        artifacts = delivered_docx_artifacts(
            session, project=project, generated_assets=generated_assets
        )
    if not artifacts:
        return

    import hashlib

    from backend.core.agent.run_python.provenance_records import (
        load_verified_documents,
    )

    records = load_verified_documents(conversation_id)
    verified_hashes = {record["sha256"] for record in records if record.get("sha256")}
    # Records written before content hashing carry an empty sha256; for
    # those sessions fall back to basename matching rather than failing
    # every in-flight run on upgrade.
    legacy_basenames = {
        os.path.basename(record["path"]).strip().lower()
        for record in records
        if not record.get("sha256")
    }

    def _is_verified(filename: str, content: bytes) -> bool:
        if hashlib.sha256(content).hexdigest() in verified_hashes:
            return True
        return os.path.basename(filename).strip().lower() in legacy_basenames

    unverified = [
        filename
        for filename, content in artifacts
        if not _is_verified(filename, content)
    ]
    if not unverified:
        return
    raise ManagedPipelineValidationError(
        "delivered document(s) were not render-verified before completion: "
        + ", ".join(sorted(unverified))
        + ". A document deliverable must be checked with run_python "
        "action=verify_document — render the pages, inspect that every "
        "section and table is complete and the layout is clean — before "
        "deliver_file. A rerun must verify each delivered .docx and only "
        "then mark the goal complete."
    )


__all__ = ["validate_document_verified"]
