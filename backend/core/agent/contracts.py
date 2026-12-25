"""Core contracts for tools that the agent loop can execute."""

from __future__ import annotations

import uuid
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    # Import-time only: permissions.py must not import contracts, so the
    # rail can be unit-tested without pulling in the tool base class.
    from backend.core.agent.loop.model_payload import PageSpec
    from backend.core.agent.permissions import ToolPreview


#: Called with ``(tool_name, mutation_kind)`` after a gated call is allowed and
#: before it runs. A run that must know afterwards whether its agent changed
#: anything (so an interrupted attempt is replayed only when it did not)
#: records the call durably here. Raising refuses the call: a change that
#: could not be recorded must not happen.
MutationRecorder = Callable[[str, str], None]
NestedToolEventSink = Callable[[str, str, dict[str, Any]], None]


@dataclass(frozen=True)
class AgentInvocationContext:
    """Per-tool-call provenance context supplied by the agent loop."""

    conversation_id: uuid.UUID | None
    model_id: str | None
    tool_name: str
    tool_call_id: str | None
    turn_index: int | None
    user_id: uuid.UUID | None = None
    run_id: str | None = None
    #: What the operator authorised for this run. Tools that gate their
    #: own side effects (sandbox egress) need it. Keeping the run context
    #: here avoids duplicating permission plumbing across tool factories.
    permission_mode: str = "approve"
    #: The run's write-ahead record of gated calls. Carried here so nested
    #: capability calls (the shell's Lodge SDK broker) record exactly like
    #: the loop's own calls instead of slipping past the record.
    mutation_recorder: MutationRecorder | None = None
    nested_tool_event_sink: NestedToolEventSink | None = None


class Tool(ABC):
    _invocation_context: AgentInvocationContext | None = None

    @abstractmethod
    def name(self) -> str: ...

    @abstractmethod
    def schema(self) -> dict: ...

    @abstractmethod
    async def execute(self, tool_input: dict) -> Any: ...

    def is_read_only(self) -> bool:
        """Whether this tool changes anything the operator owns.

        The test is *project data*, not writes in general. A tool is
        read-only when re-running it leaves the operator's entities,
        documents, tables, workspaces, and automations exactly as they
        were. Internal bookkeeping on the read path -- a provenance
        ledger entry, an idempotent legacy stamp, a cache fill -- does not
        make a tool a mutation, because there is nothing there an operator
        would want to approve or could meaningfully refuse.

        Getting this wrong in the permissive direction is a security bug:
        read-only tools are exempt from the approval rail and from the
        registry's preview ratchet. When a tool sits on the boundary,
        classify it as a mutation and give it a preview.
        """
        return False

    def search_hint(self) -> str | None:
        """Short capability phrase for lightweight tool/capability search."""
        return None

    def delegation_capabilities(self) -> frozenset[str] | None:
        """Project capabilities that authorize handing this tool to the agent.

        ``None`` (the default) delegates by the generic grade: read-only tools
        need ``agent.tool.read`` and mutating tools ``agent.tool.write``. A tool
        whose writes carry their own domain authority declares it here instead,
        and the agent may use the tool when the caller holds ANY of these plus
        agent tool access. Filing an operation proposal is governed by
        ``operation.run.propose``, not by the blanket agent write grant that
        also opens every other mutating tool. A tool that declares this must
        still check the specific capability of each action it performs.
        """
        return None

    def is_deferred(self) -> bool:
        """Whether the schema is withheld from the initial model manifest.

        A deferred tool stays dispatchable; ``tool_search`` loads its schema
        on demand. Wrappers delegate this declaration, so wrapping a tool for
        authorization or auditing never changes whether the model sees it.
        """
        return False

    def requires_source_refs(self) -> bool:
        """Whether evidence-bearing successful results must cite asset sources."""
        return False

    def uncitable_reason(self, result: Any) -> str | None:
        """Why *result* carries no citation, when that is honest rather than a lapse.

        The citation contract withholds evidence a source-ref-required tool
        returned uncited, because a tool that skipped citing must not launder
        facts into the answer. A result with no addressable asset behind it is
        a different thing: an aggregate over the ontology relations returns
        real rows and selects no id, so there is nothing to cite and nothing
        the agent can do about it. Withholding those made every such aggregate
        permanently impossible.

        Return a short explanation to declare that case; the loop then keeps
        the result and passes the explanation on to the agent, so it can make
        the next read citeable. ``None`` (the default) leaves the contract
        fully in force.

        Like ``history_token_budget``, this is deliberately the tool's own
        declaration rather than the loop sniffing result keys -- a key in the
        payload would be trusted from whatever populated the payload, and the
        point of the contract is that only the tool may vouch for its own
        provenance. Never satisfy the contract by inventing a source ref
        instead: citations resolve against the asset registry, so a fabricated
        one is either dropped or points at nothing.
        """
        return None

    def history_token_budget(self) -> int | None:
        """How much of this tool's result the model may keep, in tokens.

        ``None`` takes the standard budget, which suits a result the agent
        reads once and can re-query. Override it for a result the agent
        *works from*: a whole automation definition or an ontology profile is
        a single artifact, and shortening it does not drop the tail of a long
        list, it removes fields from the middle of the thing being reasoned
        about. Two of those were losing 5-item collections -- ``nodes``,
        ``triggers``, ``recent_runs`` -- purely because the surrounding
        payload was large, which is a budget problem wearing a pagination
        problem's clothes.

        This is deliberately the tool's own declaration rather than the
        bound sniffing result keys: the loop should not have to recognise
        two specific tools' payload shapes to size them correctly.
        """
        return None

    def paged_collections(self) -> dict[str, PageSpec]:
        """Which result collections the caller can ask for more of.

        Maps a result key (dotted for nested, e.g. ``"checks.conflicts"``) to
        the input parameters that fetch the next page. The loop bounds every
        tool result to a token budget; when a collection has to be shortened,
        this declaration is what lets it hand the model the exact call that
        returns the rest, instead of reporting the remainder as unreachable.

        Returning ``{}`` means every collection this tool returns is either
        always whole or genuinely unpageable. That is a real answer for a tool
        returning one scalar or a fixed-size struct, and a defect for one
        returning a project-sized list: a shortened undeclared collection
        strands data, and the agent is told so in as many words.
        """
        return {}

    def set_invocation_context(self, context: AgentInvocationContext) -> None:
        """Attach call-local provenance context before ``execute`` runs."""
        self._invocation_context = context

    def mutation_kind(self, tool_input: dict[str, Any]) -> str:
        """Return the provenance gate class for this call.

        ``read`` is never gated. Other values are gated by the loop once
        the tool has opted in and must return a provenance marker on success.
        """
        return "read" if self.is_read_only() else "unclassified"

    def preview(self, tool_input: dict[str, Any]) -> "ToolPreview | None":
        """Describe the change this call is about to make.

        Shown to the operator when the run's permission mode requires
        approval, so it has to name the *actual* change. "Update
        automation" is not a preview -- it asks someone to approve
        something they cannot see. Name the automation, list the node
        keys, include the SQL text or the target host.

        Read-only tools return None and are never prompted. Any tool that
        mutates must override this: the registry refuses to register a
        mutating tool that has not, because a permission rail with an
        opt-out is not a permission rail.
        """
        return None
