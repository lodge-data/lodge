"""Lineage from the documents a background agent run read to the run.

The conversation's read ledger (``record_documents_read``) is the one place
every content-returning read tool records what it returned, whichever way the
model called it (directly or through the shell SDK). When the run ends, each
located read becomes a ``consumed_by`` edge from the document to the durable
asset the run belongs to: the ontology operation run when the agent is bound to
one, otherwise the agent task's conversation. The operation run already
``produces`` the entities its effects write, so an entity's upstream lineage
reaches the source documents through the run.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from sqlmodel import Session, col, select

from backend.core.agent.run_python.provenance_records import load_document_reads
from backend.models.assets.edges import EMITTER_KIND_AGENT, EmitterEnvelope
from backend.models.documents.documents import Document
from backend.modules.assets import AssetKind
from backend.modules.managed_pipelines.typed_io.common import coerce_uuid

logger = logging.getLogger(__name__)

#: Seeded system edge type: "Upstream asset is an input to the downstream".
READ_EDGE_TYPE = "consumed_by"
READ_TOOL_NAME = "agent_document_read"
#: Bound on read edges per run. Each edge carries the document's markings to
#: everything the run produces, so an agent that opens hundreds of chunks must
#: not fan restrictions out without limit; the run records that it was cut.
MAX_READ_EDGES_PER_RUN = 200


@dataclass(frozen=True)
class AgentReadScope:
    """The run whose reads are recorded, and the asset they are linked to."""

    project_id: uuid.UUID
    tenant_id: uuid.UUID | None
    conversation_id: uuid.UUID
    user_id: uuid.UUID
    model_id: str | None
    operation_run_id: uuid.UUID | None = None

    @property
    def downstream(self) -> tuple[AssetKind, uuid.UUID]:
        if self.operation_run_id is not None:
            return AssetKind.ONTOLOGY_OPERATION, self.operation_run_id
        return AssetKind.CONVERSATION, self.conversation_id


@dataclass
class ReadLineageOutcome:
    """What the run's read lineage recorded, for the run's own result."""

    linked: int = 0
    truncated: bool = False
    error: str | None = None

    def as_dict(self) -> dict[str, object]:
        outcome: dict[str, object] = {"linked": self.linked, "truncated": self.truncated}
        if self.error is not None:
            outcome["error"] = self.error
        return outcome


def record_agent_read_lineage(
    session: Session, scope: AgentReadScope, outcome: ReadLineageOutcome | None = None
) -> int:
    """Record one located edge per opened read; returns the reads linked.

    Only reads the agent opened are in the located ledger (search results it
    was merely shown count toward coverage, not lineage). Document ids come
    from tool input, so only documents of the run's own project are linked.
    ``record_edge`` dedups on the full locator tuple, so a repeated recording
    adds nothing. At most :data:`MAX_READ_EDGES_PER_RUN` edges are written;
    ``outcome.truncated`` says when reads were left unlinked.
    """
    from backend.modules.lineage import record_edge

    located_reads = [
        (document_id, read)
        for read in load_document_reads(scope.conversation_id)
        if (document_id := coerce_uuid(read.document_id)) is not None
    ]
    if not located_reads:
        return 0
    project_document_ids = set(
        session.exec(
            select(Document.id)
            .where(col(Document.id).in_({document_id for document_id, _ in located_reads}))
            .where(Document.project_id == scope.project_id)
        ).all()
    )
    downstream_kind, downstream_id = scope.downstream
    emitter = EmitterEnvelope(
        emitter_kind=EMITTER_KIND_AGENT,
        user_id=scope.user_id,
        model_id=scope.model_id,
        conversation_id=scope.conversation_id,
        tool_name=READ_TOOL_NAME,
        run_id=scope.operation_run_id,
    )
    linked = 0
    for document_id, read in located_reads:
        if document_id not in project_document_ids:
            continue
        if linked >= MAX_READ_EDGES_PER_RUN:
            if outcome is not None:
                outcome.truncated = True
            logger.warning(
                "agent run read lineage truncated at %d edges (conversation %s)",
                MAX_READ_EDGES_PER_RUN,
                scope.conversation_id,
            )
            break
        record_edge(
            session,
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=document_id,
            downstream_kind=downstream_kind,
            downstream_id=downstream_id,
            edge_type=READ_EDGE_TYPE,
            tenant_id=scope.tenant_id,
            locator=read.locator(),
            edge_metadata={"action": "read"},
            emitter=emitter,
        )
        linked += 1
    return linked


@contextmanager
def recording_agent_reads(
    session_factory: Callable[[], Session], scope: AgentReadScope
) -> Iterator[ReadLineageOutcome]:
    """Link the run's opened reads when it ends, in a session of its own.

    The run's endpoints (the operation run or the conversation, and the
    documents) are committed before the agent starts, so the edges commit
    independently: a lineage error can never fail the run or leave it stuck
    executing, and a failed run's rollback cannot discard what it read. A
    failed run is recorded too, since its failure record should say what it
    worked from. A worker interrupt or cancellation (``BaseException``) skips
    recording and propagates at once.
    """
    outcome = ReadLineageOutcome()
    try:
        yield outcome
    except Exception:
        _record_isolated(session_factory, scope, outcome)
        raise
    _record_isolated(session_factory, scope, outcome)


def _record_isolated(
    session_factory: Callable[[], Session],
    scope: AgentReadScope,
    outcome: ReadLineageOutcome,
) -> None:
    try:
        with session_factory() as session:
            outcome.linked = record_agent_read_lineage(session, scope, outcome)
            session.commit()
    except Exception as exc:  # noqa: BLE001 - lineage must never fail the run
        outcome.error = type(exc).__name__
        logger.exception(
            "could not record read lineage for agent run (conversation %s)",
            scope.conversation_id,
        )


__all__ = [
    "MAX_READ_EDGES_PER_RUN",
    "READ_EDGE_TYPE",
    "AgentReadScope",
    "ReadLineageOutcome",
    "record_agent_read_lineage",
    "recording_agent_reads",
]
