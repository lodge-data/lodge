"""Capabilities and SSE stream routes for the research agent."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
import uuid
from dataclasses import dataclass
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from sqlalchemy.orm.attributes import flag_modified

import backend.core.agent.steering as steering
from backend.api.auth import get_current_user
from backend.api.deps import (
    get_session,
    parse_actor,
    verify_project_access,
    verify_project_capability,
)
from backend.api.research.approval_stream import with_heartbeat
from backend.api.research.background_resume import continue_after_release, resume_if_ready
from backend.api.research.contracts import (
    AgentModelOption,
    ResearchCapabilities,
    StreamRequest,
)
from backend.api.research.conversation_runtime import (
    bind_conversation_runtime_to_branch,
    load_owned_conversation_across_branches,
)
from backend.api.research.message_helpers import (
    _checkpoint_assistant_turn,
    _finalize_assistant_turn,
    _interrupted_turn_history,
    _maybe_update_title,
    _save_turn_messages,
    turn_project_context,
)
from backend.api.research.run_manager import (
    RunAlreadyActiveError,
    RunLimitExceededError,
    run_manager,
)
from backend.api.research.terminal_feedback import ensure_terminal_feedback
from backend.api.research.turn_input import prepare_turn_input
from backend.core.agent import approvals
from backend.core.agent._claim_citations import record_claim_citations
from backend.core.agent.agent_project_assets import record_artifact_source_edges
from backend.core.agent.background_work import (
    settle_chat_turn,
    take_wake_notice,
    track_changed_ids,
    waiting_for,
    wake_message,
)
from backend.core.agent.key_origin import adopt_conversation_api_key_origin
from backend.core.auth.base import AuthUser
from backend.core.embeddings.tenant_routing import search_model_config
from backend.core.io.sse import format_sse
from backend.core.llm.text import strip_think_tags
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import (
    current_project_branch_id,
    project_branch_scope,
)
from backend.models.base import utcnow
from backend.models.communications.conversations import (
    Conversation,
    Message,
)
from backend.modules.metering.customer_ai import AI_SETTINGS_PATH, AINotConfiguredError
from backend.modules.project_branches.service import active_branch
from backend.modules.search.agent_search import (
    cited_sources_from_claims,
    summarize_run_exploration,
)

router = APIRouter()

# Ephemeral progress signals: streamed to the live client so long silent
# stretches (model thinking, tool-argument drafting, compaction, liveness
# pings) stay visible, but never persisted into the conversation's replayable
# event history.
# How often a streaming turn writes itself to the database. The assistant
# message used to be written once, at turn end, so the whole transcript lived
# in process memory until then: a deploy, a dev-server reload, or a crash
# during a long turn erased everything the operator had just watched. Ten
# seconds bounds the loss without making a chatty turn write on every token.
_TURN_CHECKPOINT_SECONDS = 10.0

TRANSIENT_EVENT_TYPES = frozenset(
    {"agent_phase", "tool_pending", "tool_drafting", "heartbeat", "goal_progress"}
)

# A code beside the sentence, so the chat does not blame the model provider.
TOO_MANY_RUNS_DETAIL = {
    "code": "too_many_runs",
    "message": (
        "Several of your chats are still working. Wait for one to finish before starting another."
    ),
}

# Emit a liveness heartbeat when the agent produces no event for this long.
HEARTBEAT_INTERVAL_S = 5.0

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ResearchProviderOverride:
    """Worker-local providers captured by one detached run."""

    embedder: Any
    vectors: Any


async def _with_heartbeat(
    source,
    interval: float = HEARTBEAT_INTERVAL_S,
    *,
    conversation_id: uuid.UUID | None = None,
):
    events = with_heartbeat(
        source,
        interval=interval,
        conversation_id=conversation_id,
    )
    try:
        async for event in events:
            yield event
    finally:
        await events.aclose()


@router.get("/capabilities", response_model=ResearchCapabilities)
def research_capabilities(
    _user: AuthUser = Depends(get_current_user),
) -> ResearchCapabilities:
    """Report optional research-agent capabilities for UI warnings."""
    from backend.core.llm.dispatch import get_active_agent

    agent_configured = False
    agent_detail: str | None = None
    ai_settings_path: str | None = None
    embeddings_detail: str | None = None
    embeddings_configured = False

    # Probes, not spend: this endpoint answers "is a model set up?" for a UI
    # warning banner. Enforcing the budget here would turn an over-budget
    # tenant's capabilities check into a 429 and blank the picker, hiding the
    # configuration state the operator opened the page to see.
    with get_session() as session:
        try:
            agent = get_active_agent(session, enforce_spend_limits=False)
            agent_configured = True
            agent_detail = f"{agent.provider}:{agent.model}"
        except RuntimeError as exc:
            agent_detail = str(exc)
            if isinstance(exc, AINotConfiguredError):
                ai_settings_path = AI_SETTINGS_PATH

        try:
            # The lookup the shared embedder makes, so this matches search.
            embedder = search_model_config(session)
            embeddings_configured = True
            embeddings_detail = f"{embedder.provider}:{embedder.model}"
        except RuntimeError as exc:
            embeddings_detail = str(exc)
            if isinstance(exc, AINotConfiguredError):
                ai_settings_path = AI_SETTINGS_PATH

    return ResearchCapabilities(
        agent_configured=agent_configured,
        agent_detail=agent_detail,
        embeddings_configured=embeddings_configured,
        embeddings_detail=embeddings_detail,
        ai_settings_path=ai_settings_path,
    )


@router.get("/models", response_model=list[AgentModelOption])
def list_agent_models(
    _user: AuthUser = Depends(get_current_user),
) -> list[AgentModelOption]:
    """Models an operator may pick for an agent run.

    Filtered to tool-capable and available: a model that cannot call
    tools cannot drive this agent at all, so offering it would let the
    operator pick a run that is guaranteed to fail. Not admin-gated --
    choosing your own model is not a platform-configuration act -- but
    deliberately a narrower shape than the admin registry read.
    """
    from backend.api.research.model_policy import models_allowed_by_tenant_plan
    from backend.core.llm.dispatch import get_active_agent
    from backend.core.llm.registry import list_models
    from backend.core.middleware.tenant_context import get_tenant_id
    from backend.modules.metering.ai_funding import ChatFunding

    with get_session() as session:
        rows = [row for row in list_models(session, only_available=True) if row.supports_tools]
        rows = models_allowed_by_tenant_plan(session, rows)
        who_pays = ChatFunding(session, get_tenant_id())
        funding = {
            (row.provider, row.model_id): who_pays.of(row.provider, row.model_id) for row in rows
        }
        try:
            # Marking the default in a picker is not a spend.
            active = get_active_agent(session, enforce_spend_limits=False)
            default_key = (active.provider, active.model)
        except RuntimeError:
            # No usable agent configured: still list what exists rather
            # than returning empty, so the picker can explain itself.
            default_key = ("", "")

    return [
        AgentModelOption(
            provider=row.provider,
            model_id=row.model_id,
            display_name=row.display_name,
            context_window=row.context_window,
            supports_vision=row.supports_vision,
            is_default=(row.provider, row.model_id) == default_key,
            funding=funding[(row.provider, row.model_id)],
        )
        for row in rows
    ]


@router.post("/stream")
async def stream_research(
    body: StreamRequest,
    user: AuthUser = Depends(get_current_user),
):
    return await _stream_research(body, user, resume_checkpoint=body.resume_checkpoint)


async def _stream_research(
    body: StreamRequest,
    user: AuthUser,
    *,
    provider_override: ResearchProviderOverride | None = None,
    resume_checkpoint: bool = False,
    host_started: bool = False,
):
    """Stream a research session via SSE.

    ``host_started`` marks a turn nobody typed: work the chat was waiting for
    finished, and the host is carrying the request on.
    """
    import backend.api.research.router as research_api
    from backend.core.llm.dispatch import get_active_agent
    from backend.core.ops.spend_gate import assert_within_spend_limits, make_spend_gate

    if research_api._session_factory is None:
        raise HTTPException(status_code=503, detail="Research agent not initialized")
    embedder = (
        provider_override.embedder if provider_override is not None else research_api._embedder
    )
    vectors = provider_override.vectors if provider_override is not None else research_api._vectors
    actor_id = parse_actor(user)
    with get_session() as session:
        project = verify_project_access(session, body.project_id, user)
        verify_project_capability(
            session,
            body.project_id,
            user,
            "agent.use",
            detail="Project not found",
        )
        project_name = project.name
        if (
            body.project_branch_id is not None
            and active_branch(
                session,
                project=project,
                branch_id=body.project_branch_id,
            )
            is None
        ):
            raise HTTPException(
                status_code=404,
                detail="active simulation environment not found",
            )
        # The configured model, not a pinned one. This called
        # get_preferred_codex_agent, which filters the registry to
        # provider="chatgpt_codex" and never reads the agent_model setting --
        # so switching models left research on Codex until Codex rate-limited,
        # with nothing in the UI to say the choice had been ignored.
        #
        # The pin belongs to policy-bound work: entity-resolution adjudication
        # is categorical and quality-gated, so it keeps it. Research carries
        # no such contract, and the model picker below already lets an
        # operator override per session.
        # Enforce spend limits before kicking off the stream. Done here
        # rather than relying on the resolver's own gate because only this
        # call knows the actor, and the per-user cap has no ambient source
        # to fall back on. Being strictly stronger than the resolver's
        # check, it lets the resolve below skip its gate instead of
        # re-running the same aggregates a few lines later.
        # SpendLimitExceededError renders as 429 via the handler in
        # main.py, so there is nothing to catch here.
        assert_within_spend_limits(session, user_id=actor_id)

        try:
            if body.model_id:
                from backend.api.research.model_selection import agent_config_for_model

                agent_config = agent_config_for_model(session, body.model_id)
            else:
                agent_config = get_active_agent(session, enforce_spend_limits=False)
        except AINotConfiguredError:
            # Answered as 409 with a link to AI settings by the app handler.
            raise
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    # Verify conversation ownership if existing conversation
    conversation_id = body.conversation_id
    if conversation_id is not None:
        with get_session() as session:
            # Resolved across branches rather than within the current one. A
            # conversation is exempt from branch scoping -- it belongs to the
            # person, not to whichever branch was checked out when they opened
            # it -- so an exact-scope lookup answered "Conversation not found"
            # for a conversation that plainly exists, the moment the operator
            # moved to Main or to another branch. The attach and cancel routes
            # in this same module already resolve it this way; this one did not,
            # which is why sending a message failed while reading the transcript
            # kept working.
            conv = load_owned_conversation_across_branches(
                session,
                conversation_id=conversation_id,
                actor_id=actor_id,
                user=user,
            )
            if conv.project_id != body.project_id:
                raise HTTPException(
                    status_code=403, detail="Conversation does not belong to this project"
                )
            bind_conversation_runtime_to_branch(
                session,
                conv,
                current_project_branch_id(),
            )
            # Read while the row is still attached: the spend gate runs on
            # later iterations, long after this session closes and `conv`
            # is detached.
            conversation_tenant_id = conv.tenant_id
    else:
        with get_session() as session:
            conv = Conversation(
                project_id=body.project_id,
                user_id=actor_id,
                title=body.question[:100],
                project_branch_id=current_project_branch_id(),
            )
            session.add(conv)
            session.commit()
            session.refresh(conv)
            conversation_id = conv.id
            conversation_tenant_id = conv.tenant_id

    with get_session() as session:
        adopt_conversation_api_key_origin(session, conversation_id=conversation_id, auth_user=user)

    # Reject a duplicate or over-limit run before persisting anything, so
    # a rejected submit leaves no stray user message. These mirror the
    # authoritative checks in run_manager.start() (whose SET NX guard is
    # the real cross-worker arbiter); the client attaches to the live run
    # instead of starting a second one.
    if await run_manager.is_active(conversation_id):
        raise HTTPException(
            status_code=409,
            detail="A run is already in progress for this conversation.",
        )
    if await run_manager.user_at_run_limit(actor_id):
        raise HTTPException(
            status_code=429,
            detail=TOO_MANY_RUNS_DETAIL,
        )

    if embedder is not None and await embedder.available_dimension() is None:
        # No search model for this tenant yet: the agent runs without document
        # search tools. Checked per run, so one connected since startup is used.
        embedder = None

    messages, model_session_state, user_message_id = prepare_turn_input(
        body, conversation_id, resume_checkpoint=resume_checkpoint
    )
    with get_session() as session:
        wake_notice = take_wake_notice(session, conversation_id)
    if host_started:
        messages.append(wake_message(wake_notice))
    elif wake_notice is not None:
        # Work finished just as the person wrote. Their message stays last.
        position = len(messages) if resume_checkpoint else len(messages) - 1
        messages.insert(position, wake_message(wake_notice))
    from backend.core.agent.model_admission import save_native_model_admission

    model_admission = save_native_model_admission(
        research_api._session_factory,
        project_id=body.project_id,
        conversation_id=conversation_id,
        message_id=user_message_id,
        caller=user,
    )

    # An explicit Stop trips this (via run_manager.cancel); run_session breaks
    # at its next event boundary so the partial turn still persists. Closing
    # the SSE viewer (a reload) never sets it — that only stops watching.
    cancel_event = asyncio.Event()
    checkpointed = asyncio.Event()

    chat_waits = False

    async def run_session(publish):
        from backend.core.agent.context import build_agent_context
        from backend.core.agent.loop import AgentLoop
        from backend.core.agent.prompts import build_system_prompt
        from backend.core.agent.tool_discovery import initially_visible_tools

        changed_ids = track_changed_ids()
        tools, data_sources = build_agent_context(
            project_id=body.project_id,
            user_id=actor_id,
            embedder=embedder,
            vectors=vectors,
            session_factory=research_api._session_factory,
            conversation_id=conversation_id,
            auth_user=user,
            model_admission=model_admission,
            # A chat has no goal to manage: it runs until the request is done
            # and the host brings it back when work it started finishes.
            allow_goal_creation=False,
            goal_tools_visible=False,
        )
        # Read through the model's own authorized overview tool, so the block
        # carries exactly this caller's access on this run's branch.
        project_context = await turn_project_context(
            conversation_id, tools, str(current_project_branch_id() or "main")
        )

        agent = AgentLoop(
            api_key=agent_config.api_key,
            model=agent_config.model,
            tools=tools,
            # The entry check above runs once, before the first token. A
            # run-to-completion chat can spend for hours after it, so the
            # loop re-asks each iteration.
            spend_gate=make_spend_gate(
                research_api._session_factory,
                tenant_id=conversation_tenant_id,
                user_id=actor_id,
            ),
            system_prompt=build_system_prompt(
                project_name,
                initially_visible_tools(tools),
                data_sources,
                # Guide the model to visually inspect its renders only when
                # images can actually reach it (see AgentConfig.images_to_model).
                supports_vision_images=getattr(agent_config, "images_to_model", False),
                project_context=project_context["text"] if project_context else None,
            ),
            base_url=agent_config.base_url,
            provider=agent_config.provider,
            client_type=agent_config.client_type,
            supports_reasoning=agent_config.supports_reasoning,
            max_tokens=agent_config.output_token_ceiling,
            context_window=agent_config.context_window,
            conversation_id=conversation_id,
            user_id=actor_id,
            # Defaults to APPROVE inside the loop when unset, so an
            # unmigrated conversation prompts rather than auto-applying.
            permission_mode=body.permission_mode,
            steering_drain=lambda: steering.drain_steering_texts(conversation_id),
            supports_vision=getattr(agent_config, "images_to_model", False),
            model_session_state=model_session_state,
        )

        # Open the mid-run steering window: POST /conversations/{id}/steer
        # now queues operator messages that the loop injects between
        # iterations. Closed (plus a final drain) in the finally below.
        steering.mark_run_active(conversation_id)

        publish(f'event: conversation\ndata: {{"conversation_id": "{conversation_id}"}}\n\n')
        # Tell the client the DB id of the user message it just
        # optimistically rendered so Retry/Edit can key off it.
        if user_message_id is not None:
            publish(f'event: user_message\ndata: {{"id": "{user_message_id}"}}\n\n')

        full_response = ""
        research_events = []
        # Visible text streamed as ``text_delta`` since the last
        # consolidation boundary. Persisted ``research_events`` store
        # consolidated ``text`` entries (narration segments + finals),
        # never individual deltas, so history rendering is unchanged.
        pending_stream_text = ""
        assistant_message_id: Optional[uuid.UUID] = None
        turn_failed = False
        turn_settled = False
        nonlocal chat_waits
        last_checkpoint_at = time.monotonic()
        # The assistant row is stamped with the turn's start, not with whenever
        # it first got written. Steering messages persist the instant they are
        # sent, and the transcript orders by created_at, so a row stamped at
        # first-checkpoint would sort after any steer sent in the first ten
        # seconds and before every later one.
        turn_started_at = utcnow()

        try:
            # ``aclosing`` guarantees the heartbeat wrapper's shutdown (await
            # the pending read, close the run generator) completes BEFORE the
            # persistence ``finally`` below reads agent.full_messages — a bare
            # ``break`` would otherwise leave the run task executing
            # concurrently with persistence.
            async with contextlib.aclosing(
                _with_heartbeat(agent.run(messages), conversation_id=conversation_id)
            ) as run_events:
                async for event in run_events:
                    if cancel_event.is_set():
                        # Explicit stop: leave the loop so the finally below
                        # persists what streamed so far, then end the turn.
                        break
                    if event.type == "done" and event.data.get("checkpointed") is not True:
                        turn_settled = True
                        awaited = await asyncio.to_thread(
                            settle_chat_turn,
                            research_api._session_factory,
                            conversation_id=conversation_id,
                            outcome="failed" if turn_failed else "finished",
                            started_at=turn_started_at,
                            changed_ids=changed_ids,
                        )
                        chat_waits = awaited is not None
                        if awaited is not None:
                            event.data = {**event.data, "waiting_for": awaited}
                    publish(event.to_sse())
                    if event.type == "error":
                        turn_failed = True
                    if event.type == "done" and event.data.get("checkpointed") is True:
                        checkpointed.set()
                    # Durability checkpoint. The assistant message used to be
                    # written once, at turn end, so the entire transcript
                    # lived in process memory until then -- a deploy, reload,
                    # or crash during a long turn erased everything the
                    # operator had just watched stream. Persist the turn-so-
                    # far on an interval; a process death now loses at most
                    # the last interval, and the row doubles as the
                    # crash-recovered transcript.
                    now = time.monotonic()
                    if now - last_checkpoint_at >= _TURN_CHECKPOINT_SECONDS and (
                        full_response or research_events or pending_stream_text
                    ):
                        last_checkpoint_at = now
                        checkpoint_events = list(research_events)
                        if pending_stream_text:
                            checkpoint_events.append({"type": "text", "text": pending_stream_text})
                        assistant_message_id = await asyncio.to_thread(
                            _checkpoint_assistant_turn,
                            conversation_id,
                            assistant_message_id,
                            full_response + pending_stream_text,
                            checkpoint_events,
                            turn_started_at,
                        )
                    if event.type in TRANSIENT_EVENT_TYPES:
                        # Live progress only — never part of the replayable
                        # conversation history.
                        continue
                    if event.type == "text_delta":
                        pending_stream_text += str(event.data.get("text") or "")
                        continue
                    if event.type == "text_final":
                        final_text = str(event.data.get("text") or "")
                        full_response += final_text
                        # The final replaces everything streamed since the
                        # last boundary (mirrors the client reconciliation).
                        pending_stream_text = ""
                        if final_text:
                            research_events.append({"type": "text", "text": final_text})
                        continue
                    if pending_stream_text and event.type in (
                        "tool_start",
                        "tool_result",
                        "error",
                    ):
                        # These events close the live text block on the
                        # client; store the streamed narration segment so a
                        # reload renders exactly what the operator watched.
                        research_events.append({"type": "text", "text": pending_stream_text})
                        pending_stream_text = ""
                    research_events.append({"type": event.type, **event.data})
        finally:
            # Close the steering window first so new steer POSTs 404
            # (the client falls back to its local queue), then drain
            # messages that raced past the loop's last iteration-top
            # drain. Appending them to the turn history keeps them in
            # the next run's LLM context; the steer endpoint already
            # persisted them to the visible transcript. Skipped when
            # the loop never handed back its history (e.g. client
            # disconnect mid-iteration) -- saving a steering-only
            # history would clobber the conversation's real context.
            if cancel_event.is_set():
                # Codex appends a model-visible <turn_aborted> item to the
                # established thread and flushes it before TurnAborted. Do the
                # same against the replay loaded at run start: cancellation can
                # arrive before the task has published its live history, and a
                # one-message checkpoint must never replace the whole thread.
                agent.full_messages = _interrupted_turn_history(
                    messages,
                    agent.full_messages,
                )
            steering.clear_run_active(conversation_id)
            # Drop any prompt this run was blocked on. The waiting task is
            # gone once the generator closes, so leaving the envelope in
            # Redis would show a reconnecting client an approval nobody is
            # listening for -- clicking it would appear to do nothing.
            approvals.clear_conversation(conversation_id)
            approvals.clear_listener(conversation_id)
            cut_off = (
                run_manager.closing
                and not turn_settled
                and not turn_failed
                and not cancel_event.is_set()
            )
            if not turn_settled:
                # The next turn runs without anyone there to approve a step, so
                # a chat that asks first is left for the person to carry on.
                carries_on = cut_off and body.permission_mode == "auto"
                awaited = settle_chat_turn(
                    get_session,
                    conversation_id=conversation_id,
                    outcome=(
                        "stopped"
                        if cancel_event.is_set()
                        else "cut_off"
                        if carries_on
                        else "failed"
                    ),
                    started_at=turn_started_at,
                    changed_ids=changed_ids,
                )
                chat_waits = awaited is not None
            # Host approvals are scoped to the chat, not to one turn, so
            # they intentionally survive here; only the run-scoped state
            # is dropped.
            leftover_steering = steering.drain_steering_texts(conversation_id)
            if agent.full_messages:
                for leftover_text in leftover_steering:
                    agent.full_messages.append(steering.steering_user_message(leftover_text))
            if pending_stream_text:
                # Stream ended mid-segment (client disconnect or LLM
                # failure after deltas went out). Keep the partial text
                # in the transcript; the persisted message content still
                # only carries validated final text.
                research_events.append({"type": "text", "text": pending_stream_text})
                pending_stream_text = ""
            final_response = strip_think_tags(full_response)
            terminal_feedback = (
                None
                if cut_off and chat_waits
                else ensure_terminal_feedback(
                    final_response,
                    research_events,
                    cancelled=cancel_event.is_set(),
                    cut_off=cut_off,
                )
            )
            if terminal_feedback is not None:
                publish(format_sse(*terminal_feedback))
            if full_response or research_events:
                # The live stream showed every render's pages; persist only the
                # most recent so a multi-verify turn does not store megabytes of
                # base64 in message metadata that loads on every open.
                _bound_persisted_page_previews(research_events)
                persisted_response = _postprocess_assistant_response(
                    final_response,
                    research_events,
                )
                assistant_message_id = _finalize_assistant_turn(
                    conversation_id,
                    assistant_message_id,
                    persisted_response,
                    metadata={"research_events": research_events},
                    started_at=turn_started_at,
                )
                final_claim_citations = getattr(agent, "final_claim_citations", [])
                delivered_artifacts = getattr(agent, "delivered_artifacts", [])

                def _persist_citations_and_provenance() -> list:
                    recorded: list = []
                    session_factory = research_api._session_factory
                    if session_factory is None:
                        return recorded
                    with session_factory() as citation_session:
                        conv = citation_session.get(Conversation, conversation_id)
                        if conv is None:
                            return recorded
                        message_meta_updates: dict = {}
                        if final_claim_citations:
                            recorded = record_claim_citations(
                                citation_session,
                                conversation_id=conversation_id,
                                message_id=assistant_message_id,
                                text=persisted_response,
                                payload=final_claim_citations,
                                user_id=actor_id,
                                model_id=agent_config.model,
                                tenant_id=conv.tenant_id,
                                project_id=conv.project_id,
                            )
                            message_meta_updates["claim_citations"] = recorded
                            # Full consulted-source list (beyond the per-claim
                            # cap) for the chat "view all sources" view, so it
                            # survives reload alongside the citations.
                            message_meta_updates["claim_all_sources"] = _all_sources_for_ui(
                                getattr(agent, "consulted_source_refs", [])
                            )
                        if delivered_artifacts:
                            # Link every source the run consulted to the
                            # delivered artifact(s) — the artifact's
                            # provenance, beyond the conversation edge.
                            record_artifact_source_edges(
                                citation_session,
                                project_id=conv.project_id,
                                conversation_id=conversation_id,
                                user_id=actor_id,
                                model_id=agent_config.model,
                                artifacts=delivered_artifacts,
                                source_refs=getattr(agent, "consulted_source_refs", []),
                                claim_citations=final_claim_citations,
                                refs_truncated=getattr(agent, "consulted_refs_truncated", False),
                            )
                        coverage = summarize_run_exploration(
                            citation_session,
                            conversation_id=conversation_id,
                            consulted_refs=getattr(agent, "consulted_source_refs", []),
                            cited_refs=cited_sources_from_claims(final_claim_citations),
                        )
                        if coverage:
                            message_meta_updates["search_coverage"] = coverage
                        if message_meta_updates:
                            msg = citation_session.get(Message, assistant_message_id)
                            if msg is not None:
                                meta = dict(msg.metadata_json or {})
                                meta.update(message_meta_updates)
                                msg.metadata_json = meta
                                flag_modified(msg, "metadata_json")
                                citation_session.add(msg)
                        citation_session.commit()
                    return recorded

                recorded_claim_citations = []
                consulted_any = bool(getattr(agent, "consulted_source_refs", []))
                if final_claim_citations or delivered_artifacts or consulted_any:
                    # DB writes off the event loop: edge inserts scale with
                    # the consulted-source count and would otherwise stall
                    # every live SSE stream on this worker.
                    recorded_claim_citations = await asyncio.to_thread(
                        _persist_citations_and_provenance
                    )
                    if recorded_claim_citations:
                        publish(
                            format_sse(
                                "claim_citations",
                                {
                                    "claims": recorded_claim_citations,
                                    "all_sources": _all_sources_for_ui(
                                        getattr(agent, "consulted_source_refs", [])
                                    ),
                                },
                            )
                        )
                publish(f'event: assistant_message\ndata: {{"id": "{assistant_message_id}"}}\n\n')
                # Auto-generate title from first exchange
                if not resume_checkpoint:
                    _maybe_update_title(conversation_id, body.question, persisted_response)
                if not checkpointed.is_set() and not cut_off:
                    _replace_last_assistant_content(agent.full_messages, persisted_response)
                # Save the full message array for follow-up context
                _save_turn_messages(
                    conversation_id,
                    agent.full_messages,
                    getattr(agent, "model_session_state", None),
                    project_context,
                )
            # Record token usage and cost regardless of whether the stream
            # completed or the client disconnected mid-run. Best-effort:
            # usage_ops.record_usage catches its own exceptions.
            import backend.core.ops.token_usage as usage_ops_record

            if agent.total_input_tokens > 0 or agent.total_output_tokens > 0:
                with get_session() as record_session:
                    usage_ops_record.record_usage(
                        session=record_session,
                        user_id=actor_id,
                        provider=agent_config.provider,
                        model_id=agent_config.model,
                        input_tokens=agent.unfunded_input_tokens,
                        output_tokens=agent.unfunded_output_tokens,
                        cached_input_tokens=agent.unfunded_cached_input_tokens,
                        conversation_id=conversation_id,
                    )

    async def resume_when_work_finishes() -> None:
        if not chat_waits or cancel_event.is_set():
            return
        if run_manager.closing:
            # No time left to watch: hand the chat over now, or leave it to the scheduler.
            await asyncio.to_thread(resume_if_ready, conversation_id, get_session)
            return
        continue_after_release(conversation_id, get_session)

    # Run the loop as a detached task that buffers its events and runs
    # its own persistence; the HTTP response only tails it. A reload
    # cancels the viewer below, never the run, so the turn finishes and
    # is saved regardless of the client connection.
    try:
        # asyncio.create_task copies the current context. The detached agent
        # run therefore retains the scopes stamped here after the HTTP request
        # has returned: the tenant scope (which the fail-closed
        # TenantScopedBackend requires for every object-storage call the loop
        # makes, e.g. staging chat attachments) and, when a branch is pinned,
        # the environment scope for every governed ontology/operations tool
        # call. The worker launch path stamps tenant scope the same way
        # (backend/workers/agent_goals.py).
        with tenant_scope(conversation_tenant_id):
            if body.project_branch_id is None:
                await run_manager.start(
                    conversation_id,
                    run_session,
                    user_id=actor_id,
                    cancel_event=cancel_event,
                    on_released=resume_when_work_finishes,
                )
            else:
                with project_branch_scope(body.project_branch_id):
                    await run_manager.start(
                        conversation_id,
                        run_session,
                        user_id=actor_id,
                        cancel_event=cancel_event,
                        on_released=resume_when_work_finishes,
                    )
    except RunAlreadyActiveError:
        raise HTTPException(
            status_code=409,
            detail="A run is already in progress for this conversation.",
        ) from None
    except RunLimitExceededError:
        raise HTTPException(
            status_code=429,
            detail=TOO_MANY_RUNS_DETAIL,
        ) from None

    return StreamingResponse(
        run_manager.viewer(conversation_id),
        media_type="text/event-stream",
        # Disable proxy buffering so SSE events reach the browser as they
        # are produced. Without this, nginx (the /api/ location buffers by
        # default) holds the whole event stream and the client sits on a
        # spinner until the turn ends or the read timeout cuts it — the
        # same header every other SSE endpoint here sets (jobs/stream.py,
        # managed_pipelines/run_live_controls.py).
        headers={"X-Accel-Buffering": "no", "Cache-Control": "no-cache"},
    )


@router.get("/stream/{conversation_id}/attach")
async def attach_run(
    conversation_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
):
    """Reattach to an in-progress run after a reload or network drop.

    Replays the run's buffered events from the start, then tails live
    events to completion. 404 when no run is active for the conversation
    (the client then just reloads the persisted transcript).
    """
    actor_id = parse_actor(user)
    with get_session() as session:
        load_owned_conversation_across_branches(
            session,
            conversation_id=conversation_id,
            actor_id=actor_id,
            user=user,
        )

    if not await run_manager.is_active(conversation_id):
        # A finished run's full transcript is already persisted; the
        # client renders it from history instead of replaying a buffer
        # into a fresh bubble (which would flash and then dedup away).
        raise HTTPException(status_code=404, detail="No active run for this conversation")

    return StreamingResponse(
        run_manager.viewer(conversation_id),
        media_type="text/event-stream",
        # Disable proxy buffering so SSE events reach the browser as they
        # are produced. Without this, nginx (the /api/ location buffers by
        # default) holds the whole event stream and the client sits on a
        # spinner until the turn ends or the read timeout cuts it — the
        # same header every other SSE endpoint here sets (jobs/stream.py,
        # managed_pipelines/run_live_controls.py).
        headers={"X-Accel-Buffering": "no", "Cache-Control": "no-cache"},
    )


@router.get("/stream/{conversation_id}/active")
async def active_run_status(
    conversation_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
):
    """Whether a run is in progress, and what an idle chat waits for.

    ``waiting_for`` names the background work whose end starts the chat's next
    turn by itself. The client keeps asking while it is set, then attaches. It
    is also set while a run is in progress, because a turn that hands over is
    still closing when the client asks.
    """

    def awaited_work() -> str | None:
        with get_session() as session:
            load_owned_conversation_across_branches(
                session,
                conversation_id=conversation_id,
                actor_id=parse_actor(user),
                user=user,
            )
            return waiting_for(session, conversation_id)

    # Idle chats ask this every few seconds, so it stays off the event loop.
    awaited = await asyncio.to_thread(awaited_work)
    active = await run_manager.is_active(conversation_id)
    return {"active": active, "waiting_for": awaited}


@router.post("/stream/{conversation_id}/cancel", status_code=202)
async def cancel_run(
    conversation_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
):
    """Stop an in-progress agent turn (the composer's Stop button).

    Unlike closing the SSE (a reload), which only stops *viewing*, this halts
    the current run and forgets the work the chat was waiting for. The work itself
    keeps running. Returns 202 whether or not a run was active (idempotent).
    """
    actor_id = parse_actor(user)
    with get_session() as session:
        conversation = load_owned_conversation_across_branches(
            session,
            conversation_id=conversation_id,
            actor_id=actor_id,
            user=user,
        )
        project_branch_id = conversation.project_branch_id

    # Stop means stop: a chat waiting for background work must not start again
    # by itself. Settled before the live task is signalled, so the sweep cannot
    # win the race.
    from backend.core.ontology.branch_scope import selected_branch_scope

    with selected_branch_scope(project_branch_id):
        settle_chat_turn(
            get_session,
            conversation_id=conversation_id,
            outcome="stopped",
            started_at=utcnow(),
            changed_ids=set(),
        )
    cancelled = await run_manager.cancel(conversation_id)
    return {"cancelled": cancelled}


def _postprocess_assistant_response(text: str, events: list[dict]) -> str:
    if not text.strip():
        # A cancelled or mid-run-terminated loop has no final answer; fall
        # back to the last narration segment so the bubble shows what the
        # model last said instead of rendering empty next to the steps bar.
        text = _last_narration_text(events)
    if not _created_workflow_automation(events):
        return text
    return text.strip()


def _last_narration_text(events: list[dict]) -> str:
    for event in reversed(events):
        if event.get("type") == "text":
            narration = str(event.get("text") or "").strip()
            if narration:
                return narration
    return ""


def _bound_persisted_page_previews(events: list[dict]) -> None:
    """Keep rendered page previews only on the most recent tool_result that
    carries them, collapsing earlier ones to a count. The live stream already
    showed every render; persisting all of them would pile megabytes of base64
    into the message metadata that loads on every conversation open."""
    indices = [
        i
        for i, event in enumerate(events)
        if event.get("type") == "tool_result"
        and isinstance(event.get("result"), dict)
        and event["result"].get("page_previews")
    ]
    for i in indices[:-1]:
        result = dict(events[i]["result"])
        omitted = len(result.get("page_previews") or [])
        result.pop("page_previews", None)
        result["page_previews_omitted"] = omitted
        events[i] = {**events[i], "result": result}


# Cap the "all sources" list surfaced to the UI. consulted_source_refs is
# bounded by PROVENANCE_REFS_CAP (2000) for safety, but a real turn consults
# far fewer; this keeps the event/metadata payload small even in the tail.
_MAX_UI_SOURCES = 200


def _all_sources_for_ui(refs: list[dict]) -> list[dict]:
    """Project the run's consulted source refs to the minimal display shape
    for the chat "view all sources" list. Refs are already deduplicated by
    ``ref_key`` when recorded, so this only selects fields and caps length."""
    out: list[dict] = []
    for ref in refs:
        if not isinstance(ref, dict):
            continue
        kind = ref.get("kind")
        asset_id = ref.get("id")
        if not isinstance(kind, str) or not isinstance(asset_id, str):
            continue
        out.append(
            {
                "kind": kind,
                "id": asset_id,
                "locator": ref.get("locator"),
                "label": ref.get("label"),
            }
        )
        if len(out) >= _MAX_UI_SOURCES:
            break
    return out


def _created_workflow_automation(events: list[dict]) -> bool:
    for event in events:
        if event.get("type") != "tool_result":
            continue
        result = event.get("result")
        if not isinstance(result, dict):
            continue
        if result.get("render_hint") == "pipeline_generated_workflow":
            return True
        command = result.get("command")
        if isinstance(command, dict) and command.get("open_workspace") == "workflow_automation":
            return True
    return False


def _replace_last_assistant_content(messages: list[dict], content: str) -> None:
    for message in reversed(messages):
        if message.get("role") == "assistant" and not message.get("tool_calls"):
            message["content"] = content
            return
    if content:
        messages.append({"role": "assistant", "content": content})
