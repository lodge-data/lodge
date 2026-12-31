"""
Core agent loop modeled after Codex-style persistent tool execution.

The LLM orchestrates its own research by calling tools as needed.
The loop runs until the LLM responds with plain text (no tool calls).
Uses the OpenAI-compatible API format so it works with any provider
(MiniMax, OpenAI, Anthropic, Groq, etc.).
"""

import asyncio
import json
import logging
import time
import uuid
from collections.abc import AsyncGenerator, Callable
from contextlib import aclosing, nullcontext
from typing import Any, AsyncIterator, cast

from openai import AsyncOpenAI

from backend.core.agent import approvals, permissions
from backend.core.agent._claim_citations import build_claim_citation_payload
from backend.core.agent._fact_write_enforcement import warn_if_missing_asset_refs
from backend.core.agent._source_refs import (
    SOURCE_REFS_UNAVAILABLE_KEY,
    collect_source_refs,
    ref_key,
)
from backend.core.agent.background_work import note_changed_ids
from backend.core.agent.compact import compact_threshold, estimate_tokens
from backend.core.agent.contracts import AgentInvocationContext, MutationRecorder, Tool
from backend.core.agent.events import AgentEvent
from backend.core.agent.loop.compaction_pass import (
    IterationCompaction,
    announced_compaction_tokens,
    recover_from_native_compaction_failure,
    run_iteration_compaction,
)
from backend.core.agent.loop.error_messages import (
    EMPTY_AFTER_TOOLS_DETAIL,
    EMPTY_AFTER_TOOLS_MESSAGE,
    REPEATED_OUTPUT_DETAIL,
    REPEATED_OUTPUT_MESSAGE,
    agent_error_code,
    agent_error_detail,
    terminal_goal_status_for_error,
)
from backend.core.agent.loop.goal_continuation import (
    GoalArtifactRecorder,
    GoalCompletionRecorder,
    GoalContinuationController,
    GoalUsageRecorder,
)
from backend.core.agent.loop.helpers import (
    MAX_ITERATIONS,
    _agent_error_message,
    _json_safe,
    _parse_tool_result,
    _provider_tool_call_extra_content,
    _text_delta_ready,
    _tool_error_message,
    _tool_result_has_evidence,
)
from backend.core.agent.loop.interrupted import step_retry_wait
from backend.core.agent.loop.messages import (
    build_assistant_tool_calls,
    build_tool_history_content,
    sanitize_messages_for_provider,
    split_tool_result_payload,
)
from backend.core.agent.loop.model_session import (
    ModelSession,
    ResponsesHostCompactionRequired,
    create_model_session,
)
from backend.core.agent.loop.nested_events import NestedEvents, execute_scoped
from backend.core.agent.loop.runner_support import (
    _goal_event_from_tool_result,
    _rejected_completion_events,
    _visual_verification_unavailable_context,
)
from backend.core.agent.loop.text_quality import degenerate_repetition
from backend.core.agent.loop.tool_branch_scope import ToolBranchScope
from backend.core.agent.loop.tool_errors import (
    GOAL_BUDGET_LIMITED_ERROR,
    SameResponseCallCache,
    normalize_tool_error,
    truncated_arguments_error,
)
from backend.core.agent.loop.ui_payload import bound_ui_tool_result
from backend.core.agent.loop.vision import (
    IMAGES_NOTE_KEY,
    drop_older_images,
    extract_vision_images,
    tool_images,
)
from backend.core.agent.provenance import provenance_emitted
from backend.core.agent.steering import steering_user_message
from backend.core.agent.tool_discovery import load_deferred_tool_schemas
from backend.core.agent.verification import verify_completion
from backend.core.llm.text import StreamingThinkTagStripper
from backend.core.ops.spend_gate import SpendLimitExceededError
from backend.core.ops.usage_introspection import (
    UsageDetails,
    extract_usage_details,
    log_usage_observation,
)

logger = logging.getLogger(__name__)

# Safety cap on the per-run provenance ledger. Far above any real run (the
# densest observed runs accumulate well under a hundred unique refs); hitting
# it sets consulted_refs_truncated so downstream lineage is flagged, never
# silently incomplete.
PROVENANCE_REFS_CAP = 2000

# How often ``tool_drafting`` progress events fire while the model streams a
# tool call's argument payload (large workspace writes stream for minutes).
DRAFT_PROGRESS_INTERVAL_S = 2.0


def _log_stranded_collections(tool_name: str, report: dict[str, Any]) -> None:
    """Surface any result data the agent was shown but cannot retrieve.

    A shortened collection with no ``retrieve_with`` is data the model knows
    exists and has no way to reach -- the failure mode that makes an agent
    stop and say it cannot safely enumerate the rest. It is a defect in the
    tool (a missing ``paged_collections`` entry), not a runtime condition, so
    it is logged at warning with the tool named for whoever fixes it.
    """

    collections = report.get("collections") if isinstance(report, dict) else None
    if isinstance(collections, dict):
        stranded = {
            path: entry["total"]
            for path, entry in collections.items()
            if isinstance(entry, dict) and "retrieve_with" not in entry
        }
        if stranded:
            logger.warning(
                "Tool %s shortened undeclared collection(s) %s; declare them in "
                "paged_collections() so the agent can retrieve the rest",
                tool_name,
                stranded,
            )
    elif isinstance(report, dict) and report.get("shape") in {"opaque", "overflow"}:
        logger.warning(
            "Tool %s returned an oversized result (%s chars) that could not be "
            "bounded structurally; the agent sees a preview it cannot page",
            tool_name,
            report.get("total_chars"),
        )


class AgentLoop:
    def __init__(
        self,
        api_key: str,
        model: str,
        tools: list[Tool],
        system_prompt: str,
        base_url: str | None = None,
        provider: str = "openai",
        client_type: str = "openai_compat",
        supports_reasoning: bool = False,
        # Must clear the largest legitimate tool-call payload, which is a
        # source file. Too low and the model minifies its own output to fit.
        max_tokens: int = 32_000,
        context_window: int = 128_000,
        conversation_id: uuid.UUID | None = None,
        user_id: uuid.UUID | None = None,
        agent_goal_state: dict[str, Any] | None = None,
        goal_usage_recorder: GoalUsageRecorder | None = None,
        goal_completion_recorder: GoalCompletionRecorder | None = None,
        goal_artifact_recorder: GoalArtifactRecorder | None = None,
        max_iterations: int | None = None,
        steering_drain: Callable[[], list[str]] | None = None,
        spend_gate: Callable[[], None] | None = None,
        supports_vision: bool = False,
        permission_mode: Any = None,
        model_session_state: dict[str, Any] | None = None,
        mutation_recorder: MutationRecorder | None = None,
    ):
        import httpx

        from backend.core.llm.client import make_async_chat_client
        from backend.core.llm.config import AgentConfig

        if provider != "chatgpt_codex" and not api_key:
            raise ValueError("AgentLoop requires an api_key for OpenAI-compatible providers.")
        self._client = make_async_chat_client(
            AgentConfig(
                api_key=api_key,
                base_url=base_url,
                model=model,
                provider=provider,
                client_type=client_type,
                supports_reasoning=supports_reasoning,
                supports_vision=supports_vision,
                user_id=user_id,
                conversation_id=conversation_id,
            ),
            timeout=httpx.Timeout(connect=10.0, read=120.0, write=10.0, pool=5.0),
        )
        self._model = model
        self._provider = provider
        self._client_type = client_type
        self._supports_reasoning = supports_reasoning
        self._run_id = uuid.uuid4().hex
        self._model_session: ModelSession | None = None
        self._model_session_state = model_session_state
        self._tools = {t.name(): t for t in tools}
        self._deferred_tool_names = {tool.name() for tool in tools if tool.is_deferred()}
        self._loaded_deferred_tool_names: set[str] = set()
        self._tool_schemas = [
            {"type": "function", "function": tool.schema()}
            for tool in tools
            if not tool.is_deferred()
        ]
        self._system_prompt = system_prompt
        self._max_tokens = max_tokens
        self._context_window = context_window
        self._conversation_id = conversation_id
        self._user_id = user_id
        self._tool_branch_scope = ToolBranchScope.from_current()
        # Parsed rather than stored raw: an unrecognised or missing mode
        # must resolve to APPROVE, never silently widen to AUTO.
        self._permission_mode = permissions.PermissionMode.parse(permission_mode)
        # Subjects the operator answered "approve for this run" on. Run
        # scoped and in-memory on purpose: a durable allowlist is a policy
        # decision with its own UI, and inferring one from a single click
        # would grant more than the operator agreed to.
        self._session_approved: set[tuple[str, str, str, bool]] = set()
        self._agent_goal_state = agent_goal_state
        self._goal_usage_recorder = goal_usage_recorder
        self._goal_completion_recorder = goal_completion_recorder
        self._goal_artifact_recorder = goal_artifact_recorder
        self._mutation_recorder = mutation_recorder
        # Interactive chat keeps the default; long-running callers
        # (scheduled agent tasks assembling large documents) pass a
        # higher cap because their turn count scales with the size of
        # the deliverable, not with operator patience.
        self._max_iterations = (
            max_iterations if max_iterations is not None and max_iterations > 0 else MAX_ITERATIONS
        )
        # Mid-run steering inbox. When supplied, the loop drains it at
        # the top of every iteration and injects each pending operator
        # message as a user turn before the next LLM call (see
        # docs/agent-ux-gap-analysis.md).
        self._steering_drain = steering_drain
        # Per-iteration spend gate. The caller resolved its AgentConfig once,
        # before the run started, so the entry check in dispatch cannot see a
        # budget that is crossed on iteration 40 of the same run -- and a long
        # agent run is exactly the shape that crosses one. Supplied as a
        # callable (like the steering drain) because AgentLoop holds no DB
        # session; the caller closes over its own session factory.
        self._spend_gate = spend_gate
        # Visual verification: feed rendered deliverable pages back to the
        # model as image content blocks only when the model accepts image
        # input. Provider adapters are responsible for translating the common
        # OpenAI-compatible image_url message parts to their native payloads.
        self._supports_vision = bool(supports_vision)
        self._images_to_model = self._supports_vision
        self.full_messages: list[dict] = []
        self.model_session_state: dict[str, Any] | None = None
        # Token usage accumulator across all iterations in a single run().
        # The caller reads these after run() completes and records them
        # via backend.core.ops.token_usage.record_usage.
        self.total_input_tokens: int = 0
        self.total_output_tokens: int = 0
        # Cache-hit subset of total_input_tokens, accumulated across turns.
        # record_usage bills these at the model's cached rate, not the full
        # input rate — the agent re-sends its growing context every turn,
        # so most prompt tokens on later turns are cache reads.
        self.total_cached_input_tokens: int = 0
        self.unfunded_input_tokens = 0
        self.unfunded_output_tokens = 0
        self.unfunded_cached_input_tokens = 0
        self.final_claim_citations: list[dict[str, object]] = []
        # Provenance ledger: every unique source ref consulted by any
        # successful tool call this run, with locators, in consult order.
        # Deliberately uncapped (safety cap only, flagged on overflow) — it
        # feeds artifact lineage edges and the claim-citation source pool,
        # so silently evicting early sources would falsify provenance.
        self.consulted_source_refs: list[dict[str, Any]] = []
        self.consulted_refs_truncated: bool = False
        # File artifacts materialized by deliver-style tool results
        # (render_hint == "artifact_materialized"), deduped by asset id.
        # Hosts record source->artifact lineage edges from these after run().
        self.delivered_artifacts: list[dict[str, Any]] = []
        self._consulted_ref_keys: set[tuple[str, str, str]] = set()
        # Everything durable this run produced, with the evidence a
        # verifier needs to judge it against the objective: row counts,
        # columns, names. Kept separate from ``delivered_artifacts``,
        # which has a lineage contract (hosts read asset_id/asset_kind
        # from it) and only covers file assets -- DataTables materialized
        # through deliver_table never appeared there, which is exactly
        # the artifact class a roster goal produces.
        persisted_artifacts = (
            agent_goal_state.get("produced_artifacts", [])
            if isinstance(agent_goal_state, dict)
            else []
        )
        self.produced_artifacts: list[dict[str, Any]] = [
            dict(item) for item in persisted_artifacts if isinstance(item, dict)
        ]

    @staticmethod
    def _safe_preview(tool: Tool, tool_input: dict) -> permissions.ToolPreview | None:
        """Build a preview, treating a broken one as "cannot be approved".

        A preview is rendering code running on model-supplied arguments,
        so it can raise on a shape nobody anticipated. Returning None here
        makes ``resolve`` block the call, which is the right direction:
        the alternative is an unreviewed mutation because the description
        of it crashed.
        """
        try:
            return tool.preview(tool_input)
        except Exception:
            logger.exception("Preview failed for tool %s", tool.name())
            return None

    async def _verify_completion(self, objective: str, claim: str):
        """Independently check a proposed completion.

        Runs on the same provider but in a fresh message list built only
        from the objective and the artifacts this run produced, so the
        verifier never inherits the reasoning that decided the work was
        done.
        """
        return await verify_completion(
            client=self._client,
            model=self._model,
            objective=objective,
            artifacts=self.produced_artifacts,
            claim=claim,
        )

    def _approval_scope(
        self,
        tool: Tool,
        tool_input: dict,
        mutation_kind: str,
    ) -> tuple[str, str, str, bool] | None:
        preview = self._safe_preview(tool, tool_input)
        if preview is None:
            return None
        return (
            tool.name(),
            mutation_kind,
            preview.subject,
            preview.reversible,
        )

    def _is_session_approved(
        self,
        tool: Tool,
        tool_input: dict,
        mutation_kind: str,
    ) -> bool:
        if not self._session_approved:
            return False
        scope = self._approval_scope(tool, tool_input, mutation_kind)
        return scope is not None and scope in self._session_approved

    def _record_consulted_refs(self, refs: list[dict[str, Any]]) -> None:
        for ref in refs:
            key = ref_key(ref)
            if key in self._consulted_ref_keys:
                continue
            if len(self.consulted_source_refs) >= PROVENANCE_REFS_CAP:
                self.consulted_refs_truncated = True
                return
            self._consulted_ref_keys.add(key)
            self.consulted_source_refs.append(ref)

    def _record_produced_artifact(self, parsed_result: Any) -> dict[str, Any] | None:
        """Record a durable output for completion verification.

        Deliberately reads the tool's own structured result rather than
        anything the model said about it. Row counts and source columns
        are what distinguish "built the roster table" from "built five
        rows of it", and only the tool result knows them.
        """
        if not isinstance(parsed_result, dict):
            return None
        hint = parsed_result.get("render_hint")

        if hint == "datatable_materialized":
            entry = {
                "kind": "datatable",
                "id": str(parsed_result.get("datatable_id") or ""),
                "display_name": str(parsed_result.get("display_name") or ""),
                "row_count": parsed_result.get("row_count"),
                "columns": parsed_result.get("columns"),
                "replaced_existing": bool(parsed_result.get("replaced")),
            }
        elif hint == "artifact_materialized":
            asset = parsed_result.get("asset")
            if not isinstance(asset, dict):
                return None
            entry = {
                "kind": str(asset.get("asset_kind") or "file"),
                "id": str(asset.get("asset_id") or ""),
                "display_name": str(asset.get("display_name") or ""),
                "filename": str(asset.get("filename") or ""),
            }
        else:
            return None

        self.produced_artifacts = [
            item
            for item in self.produced_artifacts
            if not (item.get("id") == entry["id"] and item.get("kind") == entry["kind"])
        ]
        self.produced_artifacts.append(entry)
        return entry

    def _record_delivered_artifact(self, parsed_result: Any) -> dict[str, Any] | None:
        produced_artifact = self._record_produced_artifact(parsed_result)
        if not isinstance(parsed_result, dict):
            return produced_artifact
        if parsed_result.get("render_hint") != "artifact_materialized":
            return produced_artifact
        asset = parsed_result.get("asset")
        if not isinstance(asset, dict):
            return produced_artifact
        asset_id = asset.get("asset_id")
        if not isinstance(asset_id, str) or not asset_id:
            return produced_artifact
        if any(item["asset_id"] == asset_id for item in self.delivered_artifacts):
            return produced_artifact
        self.delivered_artifacts.append(
            {
                "asset_kind": str(asset.get("asset_kind") or "file"),
                "asset_id": asset_id,
                "display_name": str(asset.get("display_name") or ""),
                "filename": str(asset.get("filename") or ""),
            }
        )
        return produced_artifact

    def _accept_token_usage(self, usage: UsageDetails) -> None:
        self.total_input_tokens += usage.prompt_tokens
        self.total_output_tokens += usage.completion_tokens
        self.total_cached_input_tokens += usage.cached_tokens
        if not usage.accounted:
            self.unfunded_input_tokens += usage.prompt_tokens
            self.unfunded_output_tokens += usage.completion_tokens
            self.unfunded_cached_input_tokens += usage.cached_tokens

    def _accept_compaction(self, compaction: IterationCompaction) -> list[dict]:
        """Publish compacted history and account for the summary model call."""

        self.full_messages = compaction.messages
        self._accept_token_usage(compaction.usage)
        return compaction.messages

    async def run(self, messages: list[dict]) -> AsyncIterator[AgentEvent]:
        """Run with one provider session and always release its transport."""
        if self._model_session is not None:
            raise RuntimeError("AgentLoop.run cannot be entered concurrently")
        self._model_session = create_model_session(
            client_type=self._client_type,
            client=lambda: self._client,
            api_key=str(getattr(self._client, "api_key", None) or "")
            if self._provider != "chatgpt_codex"
            else "",
            base_url=str(getattr(self._client, "base_url", None) or "") or None,
            provider=self._provider,
            model=self._model,
            instructions=self._system_prompt,
            prompt_cache_key=str(self._conversation_id or self._run_id),
            compact_threshold=compact_threshold(self._context_window),
            supports_reasoning=self._supports_reasoning,
            checkpoint_state=self.model_session_state or self._model_session_state,
            supports_vision=self._supports_vision,
            user_id=self._user_id,
            conversation_id=self._conversation_id,
        )
        try:
            async with aclosing(self._run_with_session(messages)) as events:
                async for event in events:
                    yield event
        finally:
            self.model_session_state = self._model_session.checkpoint_state()
            self._model_session_state = self.model_session_state
            await self._model_session.close()
            self._model_session = None

    async def _run_with_session(self, messages: list[dict]) -> AsyncGenerator[AgentEvent, None]:
        """Run the agent loop. Yields AgentEvents for SSE streaming.

        After completion, self.full_messages contains the complete
        conversation including tool calls and results.
        """
        full_messages = [{"role": "system", "content": self._system_prompt}]
        goal_controller = GoalContinuationController(
            self._agent_goal_state,
            self._goal_usage_recorder,
            self._goal_completion_recorder,
        )
        initial_goal_context = goal_controller.initial_context()
        if initial_goal_context is not None:
            full_messages.append(
                {
                    "role": "user",
                    "content": initial_goal_context,
                }
            )
        full_messages += messages
        # Codex records turn input in the thread before task execution starts.
        # Publish the equivalent history immediately: an operator can interrupt
        # while the first model request is still being prepared, before any of
        # the later event-boundary assignments below have run.
        self.full_messages = full_messages
        iteration = 0
        interrupted_tries = 0
        any_tools_this_run = False
        # A tool_search result changes the next model call's callable schema
        # set. Never checkpoint between discovery and that call: the loaded
        # manifest is intentionally run-local, so doing so makes every
        # provider rediscover the same tool after automatic continuation.
        deferred_schema_load_pending = False
        # Visible text already streamed as ``text_delta`` events since the
        # last tool event. ``text_final`` reconciles against this: when a
        # repair pass rewrites the text, the final diverges from it and
        # the client must replace the streamed content.
        segment_streamed_text = ""
        latest_goal_state: dict[str, Any] | None = self._agent_goal_state

        if goal_controller.active_goal is not None:
            yield AgentEvent(
                type="goal_update",
                data={"goal": goal_controller.active_goal},
            )

        while iteration < self._max_iterations:
            iteration += 1

            # Refuse the next turn if the payer has run out of budget mid-run.
            # Checked before the steering drain and before compaction, both of
            # which can themselves spend. A breach ends the run the same way
            # iteration exhaustion does -- a terminal event the operator can
            # read -- rather than an exception, because the work completed so
            # far is real and the caller still has to persist it.
            if self._spend_gate is not None:
                try:
                    # Off the event loop: the gate is a synchronous DB read,
                    # and this process serves every concurrent run.
                    await asyncio.to_thread(self._spend_gate)
                except SpendLimitExceededError as exc:
                    logger.warning(
                        "Agent run %s halted at iteration %d: %s",
                        self._run_id,
                        iteration,
                        exc,
                    )
                    yield AgentEvent(
                        type="error",
                        data={
                            # The refusal's safe text, not str(exc): the
                            # exception names the tenant's spend against its
                            # cap, and this event is streamed to whichever
                            # member sent the message.
                            "message": exc.refusal.client_message,
                            "code": "spend_limit_exceeded",
                            "refusal": exc.refusal.as_event_payload(),
                            # Not "blocked": a durable goal stopped for
                            # spend is resumable the moment the budget is
                            # raised or the period rolls over, and the goal
                            # audit distinguishes the two. "blocked" reads
                            # as "needs a human to unpick the work".
                            "terminal_goal_status": "usage_limited",
                        },
                    )
                    self.full_messages = full_messages
                    return

            # Drain the steering inbox before this iteration's LLM call
            # so operator messages typed mid-run redirect the agent on
            # its very next turn. Injection happens before compaction so
            # steering turns participate in the context budget like any
            # other message. A drain failure (e.g. Redis outage) must
            # never kill a live run -- the enqueue side fails loudly on
            # its own request path.
            if self._steering_drain is not None:
                try:
                    steering_texts = self._steering_drain()
                except Exception:
                    logger.exception("Steering drain failed; continuing run unsteered")
                    steering_texts = []
                for steering_text in steering_texts:
                    full_messages.append(steering_user_message(steering_text))
                    yield AgentEvent(
                        type="steering_received",
                        data={"text": steering_text},
                    )
            # Auto-compact if approaching context limit. Any tokens the
            # compaction call spends are rolled into the running totals
            # so downstream record_usage covers summary cost too. We
            # check the usage tuple directly rather than gating on
            # was_compacted — if a future branch in maybe_compact ever
            # returns non-zero usage without setting was_compacted, we
            # still record it correctly.
            #
            # Compaction takes real seconds (an LLM summary call); announce
            # it BEFORE it runs so the operator sees "compacting" instead of
            # dead air, and report the before/after sizes when it finishes.
            model_session = self._model_session
            if model_session is None:
                raise RuntimeError("Agent model session is unavailable")
            if not model_session.manages_context:
                pre_compact_tokens = announced_compaction_tokens(
                    full_messages,
                    self._context_window,
                )
                if pre_compact_tokens is not None:
                    yield AgentEvent(
                        type="agent_phase",
                        data={"phase": "compacting", "tokens": pre_compact_tokens},
                    )
                compaction = await run_iteration_compaction(
                    full_messages,
                    client=cast(AsyncOpenAI, self._client),
                    model=self._model,
                    context_window=self._context_window,
                )
                full_messages = self._accept_compaction(compaction)
                if compaction.was_compacted:
                    yield AgentEvent(
                        type="compact",
                        data={
                            "message": "Context compacted",
                            "before_tokens": compaction.before_tokens,
                            "after_tokens": compaction.after_tokens,
                        },
                    )

            # The model call is in flight from here until the first delta
            # arrives — tell the operator instead of going silent.
            yield AgentEvent(
                type="agent_phase",
                data={"phase": "waiting" if interrupted_tries else "thinking"},
            )

            # Call LLM with streaming
            tool_calls_by_index: dict[int, dict] = {}
            # ``length`` here means the turn was cut off at ``max_tokens``, so
            # any tool-call payload it carries is a truncated fragment.
            finish_reason: str | None = None
            output_collapsed = False
            text_content = ""
            buffered_visible_text = ""
            pending_delta = ""
            last_delta_flush = time.monotonic()
            # Throttle for ``tool_drafting`` progress events while the model
            # streams tool-call argument payloads.
            last_draft_emit = time.monotonic()
            text_filter = StreamingThinkTagStripper()
            has_recent_tools = any(
                m.get("role") == "assistant" and m.get("tool_calls") for m in full_messages[-10:]
            )

            try:
                provider_messages = sanitize_messages_for_provider(
                    full_messages,
                    provider=self._provider,
                    model=self._model,
                )
                stream = await model_session.create_stream(
                    messages=provider_messages,
                    tools=self._tool_schemas,
                    max_output_tokens=self._max_tokens,
                )

                # Per-call usage tracking. Count each LLM call's usage
                # exactly once, from the FINAL usage object — never summed
                # per chunk. Gemini's OpenAI-compat endpoint emits usage on
                # TWO chunks for a cache hit (an interim chunk without cache
                # details, then a final chunk carrying cached_tokens); a
                # per-chunk ``+=`` double-counts those. We fold the totals in
                # after the stream drains (see below).
                call_usage_events = 0
                last_call_usage = None
                async for chunk in stream:
                    # OpenAI emits a final chunk with usage populated and
                    # no choices when stream_options.include_usage is set.
                    chunk_usage = getattr(chunk, "usage", None)
                    if chunk_usage is not None:
                        call_usage_events += 1
                        last_call_usage = chunk_usage

                    choice = chunk.choices[0] if chunk.choices else None
                    # Absent on interim chunks, and on providers that omit it
                    # entirely, so read it the same defensive way as usage.
                    if choice is not None and getattr(choice, "finish_reason", None):
                        finish_reason = choice.finish_reason

                    delta = choice.delta if choice is not None else None
                    if delta is None:
                        continue

                    # Stream text content as live deltas, batched on
                    # sentence boundaries / a short interval so the
                    # client paints prose as it is generated instead of
                    # waiting for the full turn.
                    if delta.content:
                        visible_text = text_filter.push(delta.content)
                        if visible_text:
                            buffered_visible_text += visible_text
                            pending_delta += visible_text
                            if "\n" in visible_text and degenerate_repetition(
                                buffered_visible_text
                            ):
                                # The stream is no longer producing an answer.
                                # Stop reading it now rather than paying for
                                # the rest of the token budget in echoes. The
                                # window is line-based, so only a chunk that
                                # completes a line can change the verdict.
                                output_collapsed = True
                                break
                            now = time.monotonic()
                            if _text_delta_ready(pending_delta, now - last_delta_flush):
                                yield AgentEvent(
                                    type="text_delta",
                                    data={"text": pending_delta},
                                )
                                segment_streamed_text += pending_delta
                                pending_delta = ""
                                last_delta_flush = now

                    # Accumulate tool calls. Argument payloads for big
                    # workspace writes can stream for minutes; without the
                    # ``tool_pending`` / ``tool_drafting`` events below that
                    # whole stretch is invisible dead air to the operator.
                    if delta.tool_calls:
                        for tc in delta.tool_calls:
                            idx = tc.index
                            if idx not in tool_calls_by_index:
                                tool_calls_by_index[idx] = {
                                    "id": tc.id or "",
                                    "name": "",
                                    "arguments": "",
                                    "extra_content": None,
                                }
                            entry = tool_calls_by_index[idx]
                            if tc.id:
                                entry["id"] = tc.id
                            extra_content = _provider_tool_call_extra_content(tc)
                            if extra_content is not None:
                                entry["extra_content"] = extra_content
                            if tc.function and tc.function.name:
                                if not entry["name"]:
                                    entry["name"] = tc.function.name
                                    yield AgentEvent(
                                        type="tool_pending",
                                        data={
                                            "tool": entry["name"],
                                            "tool_call_id": entry["id"],
                                        },
                                    )
                                else:
                                    entry["name"] = tc.function.name
                            if tc.function and tc.function.arguments:
                                entry["arguments"] += tc.function.arguments
                        draft_chars = sum(
                            len(call["arguments"]) for call in tool_calls_by_index.values()
                        )
                        now = time.monotonic()
                        if now - last_draft_emit >= DRAFT_PROGRESS_INTERVAL_S:
                            last_draft_emit = now
                            latest_named = next(
                                (
                                    call["name"]
                                    for call in reversed(list(tool_calls_by_index.values()))
                                    if call["name"]
                                ),
                                "",
                            )
                            yield AgentEvent(
                                type="tool_drafting",
                                data={"tool": latest_named, "chars": draft_chars},
                            )

                if output_collapsed:
                    await _close_stream(stream)
                visible_tail = text_filter.flush()
                if visible_tail:
                    buffered_visible_text += visible_tail
                    pending_delta += visible_tail
                text_content += buffered_visible_text
                if pending_delta:
                    yield AgentEvent(type="text_delta", data={"text": pending_delta})
                    segment_streamed_text += pending_delta
                    pending_delta = ""

                if last_call_usage is not None:
                    call_usage = extract_usage_details(last_call_usage)
                    self._accept_token_usage(call_usage)
                    log_usage_observation(
                        provider=self._provider,
                        model=self._model,
                        usage=last_call_usage,
                        usage_event_count=call_usage_events,
                        conversation_id=self._conversation_id,
                    )
                latest_goal_state = await goal_controller.account_usage(
                    self.total_input_tokens + self.total_output_tokens
                )
                if latest_goal_state is not None:
                    yield AgentEvent(
                        type="goal_progress",
                        data={"goal": latest_goal_state},
                    )

            except ResponsesHostCompactionRequired as exc:
                native_failure = exc.__cause__ or exc
                logger.warning(
                    "Provider-native compaction failed; forcing host compaction and reseed: %s",
                    type(native_failure).__name__,
                )
                yield AgentEvent(
                    type="agent_phase",
                    data={
                        "phase": "compacting",
                        "tokens": estimate_tokens(full_messages),
                    },
                )
                compaction = await recover_from_native_compaction_failure(
                    full_messages,
                    client=cast(AsyncOpenAI, self._client),
                    model=self._model,
                    context_window=self._context_window,
                    session=model_session,
                )
                if not compaction.was_compacted:
                    logger.error("Host compaction failed after provider-native compaction failure")
                    yield AgentEvent(
                        type="error",
                        data={
                            "message": (
                                "Context compaction failed before the model request "
                                "could be retried."
                            ),
                            "detail": agent_error_detail(exc),
                            "terminal_goal_status": "blocked",
                        },
                    )
                    self.full_messages = full_messages
                    return
                full_messages = self._accept_compaction(compaction)
                yield AgentEvent(
                    type="compact",
                    data={
                        "message": "Context compacted after provider fallback",
                        "before_tokens": compaction.before_tokens,
                        "after_tokens": compaction.after_tokens,
                    },
                )
                # No provider output started, so retry this same model step
                # without consuming one of the run's iteration slots.
                iteration -= 1
                continue
            except Exception as exc:
                retry_wait = step_retry_wait(exc, interrupted_tries)
                if retry_wait is not None:
                    logger.warning("Model step interrupted; asking again: %s", exc)
                    if segment_streamed_text:
                        # The next try says it again from the start.
                        yield AgentEvent(
                            type="text_final",
                            data={"text": "", "replaces_stream": True},
                        )
                        segment_streamed_text = ""
                    pending_delta = ""
                    yield AgentEvent(type="agent_phase", data={"phase": "waiting"})
                    await asyncio.sleep(retry_wait)
                    interrupted_tries += 1
                    # The step never happened, so it takes no iteration slot.
                    iteration -= 1
                    continue
                logger.error("LLM API error: %s", exc, exc_info=True)
                if pending_delta:
                    # Flush the unsent tail so the partial text the
                    # operator already watched stream stays complete
                    # next to the error card.
                    yield AgentEvent(type="text_delta", data={"text": pending_delta})
                    segment_streamed_text += pending_delta
                    pending_delta = ""
                yield AgentEvent(
                    type="error",
                    data={
                        "message": _agent_error_message(exc),
                        "detail": agent_error_detail(exc),
                        "terminal_goal_status": terminal_goal_status_for_error(exc),
                        **agent_error_code(exc),
                    },
                )
                self.full_messages = full_messages
                return

            interrupted_tries = 0
            if output_collapsed:
                # Nothing from this step enters history: the echoes are not
                # an answer, and a tool call drafted alongside them was cut
                # off with the stream. The turn ends named, so the operator
                # can resend instead of watching it spin.
                yield AgentEvent(
                    type="error",
                    data={
                        "message": REPEATED_OUTPUT_MESSAGE,
                        "detail": REPEATED_OUTPUT_DETAIL,
                        "terminal_goal_status": "blocked",
                    },
                )
                self.full_messages = full_messages
                return

            # Any deferred schemas loaded before this call have now been
            # presented to the model. A tool_search executed by this call may
            # set the flag again during tool execution below.
            deferred_schema_load_pending = False

            # If no tool calls, check whether we should nudge the LLM
            # to continue (it may have narrated progress instead of
            # calling the next tool).
            if not tool_calls_by_index:
                full_messages.append({"role": "assistant", "content": text_content or ""})
                budget_context = goal_controller.take_budget_limit_context(latest_goal_state)
                if budget_context is not None:
                    full_messages.append({"role": "user", "content": budget_context})
                    continue

                completion_audit = await goal_controller.audit_pending_final(
                    text_content, self._verify_completion
                )
                if completion_audit is not None:
                    latest_goal_state, rejected, verdict = completion_audit
                    if latest_goal_state is not None:
                        yield AgentEvent(
                            type="goal_update",
                            data={"goal": latest_goal_state},
                        )
                    yield AgentEvent(
                        type="goal_verification",
                        data=verdict.to_event(),
                    )
                    if rejected:
                        for event in _rejected_completion_events(
                            verdict,
                            replaces_stream=bool(segment_streamed_text),
                        ):
                            yield event
                        self.full_messages = full_messages
                        return

                if text_content:
                    citation_check_applies = has_recent_tools or any_tools_this_run
                    if citation_check_applies and self.consulted_source_refs:
                        try:
                            self.final_claim_citations = build_claim_citation_payload(
                                text_content,
                                self.consulted_source_refs,
                            )
                        except ValueError as exc:
                            # Citation metadata is best-effort decoration around
                            # the model's accepted final answer. Codex ends the
                            # turn structurally when there are no tool calls; a
                            # metadata formatter must not invent another model
                            # turn or turn successful work into a failure.
                            logger.warning("claim citation payload omitted: %s", exc)
                    yield AgentEvent(
                        type="text_final",
                        data={
                            "text": text_content,
                            "replaces_stream": bool(segment_streamed_text)
                            and segment_streamed_text != text_content,
                        },
                    )
                elif segment_streamed_text:
                    # The model streamed text in an earlier attempt but the
                    # accepted final turn is empty -- tell the client to
                    # clear the stale streamed deltas.
                    yield AgentEvent(
                        type="text_final",
                        data={"text": "", "replaces_stream": True},
                    )
                elif any_tools_this_run:
                    # A genuinely empty completion (no tool calls, no text,
                    # nothing streamed) after real work: the nudges above are
                    # exhausted, so name the failure instead of ending the
                    # turn silently. Copy lives with the stream layer's
                    # catch-all so the two cannot drift; this variant adds
                    # the one fact the catch-all lacks, that tools did run.
                    yield AgentEvent(
                        type="error",
                        data={
                            "message": EMPTY_AFTER_TOOLS_MESSAGE,
                            "detail": EMPTY_AFTER_TOOLS_DETAIL,
                            "terminal_goal_status": "blocked",
                        },
                    )
                yield AgentEvent(type="done", data={})
                self.full_messages = full_messages
                return

            # Build assistant message with tool calls for history.
            # Validate JSON arguments -- malformed JSON from the LLM
            # would cause a 400 on the next API call if stored as-is.
            assistant_tool_calls = build_assistant_tool_calls(tool_calls_by_index)
            assistant_msg: dict = {"role": "assistant", "content": text_content or None}
            if assistant_tool_calls:
                assistant_msg["tool_calls"] = assistant_tool_calls
            full_messages.append(assistant_msg)

            # Execute tools and emit events
            # Breaker guidance is collected per call and appended only
            # after every tool message for this assistant turn is in the
            # history, so strict providers still see a contiguous
            # assistant-tool_calls -> tool-results block.
            same_response_calls = SameResponseCallCache()
            for idx in sorted(tool_calls_by_index):
                tc = tool_calls_by_index[idx]
                tool_name = tc["name"]
                tool_call_id = tc["id"]

                try:
                    tool_input = json.loads(tc["arguments"])
                    arguments_intact = True
                except json.JSONDecodeError:
                    # Running the tool on ``{}`` here would surface as a
                    # baffling "missing required field" error rather than the
                    # truth: the payload never finished streaming.
                    tool_input = {}
                    arguments_intact = False

                yield AgentEvent(
                    type="tool_start",
                    data={"tool": tool_name, "input": tool_input, "tool_call_id": tool_call_id},
                )
                # A tool event closes the live narration segment on the
                # client; text streamed before it stays as narration and
                # is never replaced by ``text_final``.
                segment_streamed_text = ""

                tool = self._tools.get(tool_name)
                cached_call = (
                    same_response_calls.get(tool_name, tool_input) if arguments_intact else None
                )
                if cached_call is not None:
                    history_content, bound_report = build_tool_history_content(
                        cached_call.parsed_result,
                        cached_call.result_str,
                        is_error=cached_call.is_error,
                        llm_override=cached_call.llm_override,
                        tool_name=tool_name,
                        tool_input=tool_input,
                        paged=tool.paged_collections() if tool is not None else None,
                        tool_budget_tokens=(
                            tool.history_token_budget() if tool is not None else None
                        ),
                        tool_call_id=tool_call_id,
                    )
                    _log_stranded_collections(tool_name, bound_report)
                    full_messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": tool_call_id,
                            "content": history_content,
                        }
                    )
                    any_tools_this_run = True
                    yield AgentEvent(
                        type="tool_result",
                        data={
                            "tool": tool_name,
                            "tool_call_id": tool_call_id,
                            "is_error": cached_call.is_error,
                            "result": cached_call.ui_result,
                            "deduplicated": True,
                        },
                    )
                    continue

                budget_exhausted = (
                    isinstance(latest_goal_state, dict)
                    and latest_goal_state.get("status") == "budget_limited"
                )
                refusal: dict[str, Any] | None
                if not arguments_intact:
                    refusal = truncated_arguments_error(finish_reason)
                elif budget_exhausted:
                    refusal = dict(GOAL_BUDGET_LIMITED_ERROR)
                else:
                    refusal = None
                if refusal is not None:
                    result_str = json.dumps(refusal)
                    is_error = True
                elif tool is None:
                    result_str = json.dumps({"error": f"Unknown tool: {tool_name}"})
                    is_error = True
                else:
                    mutation_kind = tool.mutation_kind(tool_input)
                    nested_events = NestedEvents()
                    tool.set_invocation_context(
                        AgentInvocationContext(
                            conversation_id=self._conversation_id,
                            model_id=self._model,
                            tool_name=tool_name,
                            tool_call_id=tool_call_id,
                            turn_index=iteration,
                            user_id=self._user_id,
                            run_id=self._run_id,
                            permission_mode=self._permission_mode.value,
                            mutation_recorder=self._mutation_recorder,
                            nested_tool_event_sink=nested_events.emit,
                        )
                    )
                    # Permission gate. Runs before the tool does anything,
                    # so a refusal costs nothing and an approval is the
                    # operator's, not the model's.
                    gate = permissions.resolve(
                        mode=self._permission_mode,
                        mutation_kind=mutation_kind,
                        preview=self._safe_preview(tool, tool_input),
                        already_approved=self._is_session_approved(
                            tool,
                            tool_input,
                            mutation_kind,
                        ),
                    )
                    conversation_id = self._conversation_id
                    if gate.outcome is permissions.Outcome.PROMPT and conversation_id is None:
                        # Nobody to ask. Runs without a conversation have
                        # no stream to prompt on and no operator watching
                        # (scheduled tasks, benchmarks, the tabular agent),
                        # so the honest outcome is a refusal that names the
                        # fix rather than a write nobody authorised.
                        gate = permissions.Resolution(
                            outcome=permissions.Outcome.BLOCK,
                            mutation_kind=mutation_kind,
                            preview=gate.preview,
                            reason=(
                                "This change needs operator approval, but the "
                                "run has no operator attached. Unattended runs "
                                "must be started in auto permission mode to "
                                "apply changes."
                            ),
                        )

                    if gate.outcome is permissions.Outcome.PROMPT:
                        # Yield the prompt first, then block. The stream's
                        # heartbeat wrapper races __anext__ against a timer,
                        # so the connection stays alive while we wait.
                        # Both guaranteed by the guards above: PROMPT only
                        # arises with a preview, and a None conversation was
                        # already converted to a BLOCK.
                        assert gate.preview is not None
                        assert conversation_id is not None
                        request = approvals.create_request(
                            conversation_id,
                            kind=mutation_kind,
                            subject=gate.preview.subject,
                            reason=gate.preview.summary,
                            tool=tool_name,
                            details=[
                                {"label": label, "value": value}
                                for label, value in gate.preview.details
                            ],
                            reversible=gate.preview.reversible,
                        )
                        yield AgentEvent(
                            type="approval_request",
                            data={
                                **request.to_event(),
                                "tool": tool_name,
                                "preview": gate.preview.to_event(),
                            },
                        )
                        outcome = await approvals.await_decision(request)
                        yield AgentEvent(
                            type="approval_resolved",
                            data={
                                "request_id": request.request_id,
                                "decision": outcome.decision,
                                "tool": tool_name,
                            },
                        )
                        if outcome.remember:
                            scope = self._approval_scope(
                                tool,
                                tool_input,
                                mutation_kind,
                            )
                            if scope is not None:
                                self._session_approved.add(scope)
                        if not outcome.approved:
                            gate = permissions.Resolution(
                                outcome=permissions.Outcome.BLOCK,
                                mutation_kind=mutation_kind,
                                preview=gate.preview,
                                reason=_approval_refusal_reason(outcome.decision),
                            )

                    if (
                        gate.outcome is permissions.Outcome.ALLOW
                        and self._mutation_recorder is not None
                    ):
                        try:
                            # Off the loop: the record is a database commit.
                            await asyncio.to_thread(
                                permissions.record_allowed_mutation,
                                self._mutation_recorder,
                                tool_name=tool_name,
                                mutation_kind=mutation_kind,
                            )
                        except permissions.MutationNotRecorded as exc:
                            logger.exception("Could not record %s before running it", tool_name)
                            gate = permissions.Resolution(
                                outcome=permissions.Outcome.BLOCK,
                                mutation_kind=mutation_kind,
                                preview=gate.preview,
                                reason=str(exc),
                            )

                    if gate.outcome is permissions.Outcome.BLOCK:
                        # Reported as a tool error so the model reads it and
                        # adapts. Not retryable: repeating the same call
                        # cannot change the operator's answer, and letting
                        # it retry would re-prompt in a loop.
                        result_str = json.dumps(
                            {
                                "error": gate.reason,
                                "error_kind": "permission_denied",
                                "retryable": False,
                            }
                        )
                        is_error = True
                        yield AgentEvent(
                            type="tool_result",
                            data={
                                "tool": tool_name,
                                "tool_call_id": tool_call_id,
                                "is_error": True,
                                "result": json.loads(result_str),
                            },
                        )
                        full_messages.append(
                            {
                                "role": "tool",
                                "tool_call_id": tool_call_id,
                                "content": result_str,
                            }
                        )
                        continue

                    # Flag fact-producing tool actions that
                    # omit ``asset_refs``. Observability-only — the
                    # warning never blocks the underlying write
                    # because citation emission is provenance, not a
                    # correctness gate.
                    warn_if_missing_asset_refs(
                        tool_name,
                        tool_input,
                        iteration=iteration,
                    )
                    try:
                        execution_scope = (
                            nullcontext()
                            if self._tool_branch_scope.is_checkout(tool_name, tool_input)
                            else self._tool_branch_scope.enter()
                        )
                        execution = execute_scoped(tool.execute(tool_input), execution_scope)
                        async with aclosing(nested_events.run(execution)) as events:
                            async for event in events:
                                yield event
                        result = nested_events.result
                        self._tool_branch_scope.observe_result(tool_name, result)
                        result_str = (
                            json.dumps(_json_safe(result))
                            if isinstance(result, dict)
                            else str(result)
                        )
                        is_error = _tool_error_message(result) is not None
                        if mutation_kind not in permissions.UNGATED:
                            note_changed_ids(result_str)
                        # Provenance is owed for changes to project data.
                        # ``session`` writes -- goals, the plan checklist,
                        # which tab is open -- have no lineage to record,
                        # so demanding a marker would reject every one of
                        # them. ``unclassified`` keeps its long-standing
                        # exemption here; the permission gate above is what
                        # now refuses those.
                        if (
                            not is_error
                            and mutation_kind not in permissions.UNGATED
                            and mutation_kind != permissions.UNCLASSIFIED
                            and not provenance_emitted(result)
                        ):
                            parsed_kind = mutation_kind.replace("_", " ")
                            result = {
                                "error": (
                                    f"{tool_name} completed a {parsed_kind} mutation "
                                    "without required provenance; write rejected by "
                                    "the agent provenance contract. Mutations must "
                                    "record lineage for the write, and the usual "
                                    "cause of this rejection is a call without "
                                    "valid evidence references. Retry citing assets "
                                    "you actually retrieved this run via the tool's "
                                    "evidence parameter (source_refs / asset_refs), "
                                    "where each ref is shaped "
                                    '{"kind": "<asset kind, e.g. document|entity|'
                                    'datatable>", "id": "<asset uuid>"} — for '
                                    'example [{"kind": "document", "id": '
                                    '"<uuid of a retrieved document>"}].'
                                )
                            }
                            result_str = json.dumps(result)
                            is_error = True
                    except Exception as exc:
                        logger.exception("Tool %s failed", tool_name)
                        result_str = json.dumps({"error": str(exc)})
                        is_error = True

                # Parse result for SSE event (full, untruncated)
                parsed_result = _parse_tool_result(result_str, is_error=is_error)
                if not is_error and tool_name == "tool_search" and isinstance(parsed_result, dict):
                    newly_loaded = load_deferred_tool_schemas(
                        parsed_result,
                        tools=self._tools,
                        deferred_names=self._deferred_tool_names,
                        loaded_names=self._loaded_deferred_tool_names,
                        schemas=self._tool_schemas,
                    )
                    deferred_schema_load_pending = deferred_schema_load_pending or bool(
                        newly_loaded
                    )
                goal_event = _goal_event_from_tool_result(tool_name, parsed_result)
                if not is_error and goal_event is not None:
                    goal_controller.observe_tool_goal(
                        goal_event.get("goal"),
                        cumulative_tokens=(self.total_input_tokens + self.total_output_tokens),
                    )
                    yield AgentEvent(type="goal_update", data=goal_event)
                if not is_error and tool_name == "update_plan" and isinstance(parsed_result, dict):
                    plan_state = parsed_result.get("plan")
                    if isinstance(plan_state, dict):
                        yield AgentEvent(type="plan_update", data=plan_state)
                parsed_source_refs = collect_source_refs(parsed_result) if not is_error else []
                if (
                    not is_error
                    and tool is not None
                    and tool.requires_source_refs()
                    and _tool_result_has_evidence(parsed_result)
                    and not parsed_source_refs
                ):
                    # Only the tool may vouch for its own provenance, so the
                    # exemption is its declaration rather than a payload key
                    # anything upstream of here could have set.
                    uncitable_reason = tool.uncitable_reason(parsed_result)
                    if uncitable_reason is None:
                        parsed_result = {
                            "error": (
                                f"{tool_name} returned evidence without source_refs; "
                                "this violates the agent citation contract."
                            )
                        }
                        is_error = True
                    elif isinstance(parsed_result, dict):
                        # Pass the reason on, so the agent knows the result
                        # stands and how to make the next read citeable.
                        parsed_result[SOURCE_REFS_UNAVAILABLE_KEY] = uncitable_reason
                    result_str = json.dumps(parsed_result)
                    parsed_source_refs = []

                if is_error:
                    # Tool-error contract: every error result carries
                    # ``error`` plus machine-usable ``error_kind`` (where
                    # derivable) and ``retryable`` fields.
                    parsed_result = normalize_tool_error(parsed_result)
                    result_str = json.dumps(parsed_result)

                visual_verification_guidance = None
                if (
                    not is_error
                    and not self._images_to_model
                    and extract_vision_images(parsed_result)
                ):
                    visual_verification_guidance = _visual_verification_unavailable_context(
                        self._provider
                    )
                    if isinstance(parsed_result, dict):
                        parsed_result = {
                            **parsed_result,
                            "visual_verification_unavailable": True,
                            "visual_verification_unavailable_reason": (
                                "Rendered images are available for operator review, "
                                "but the active agent model transport cannot receive "
                                "image input. The agent has not visually inspected "
                                "this render."
                            ),
                        }
                        result_str = json.dumps(_json_safe(parsed_result))

                ui_result, llm_override = split_tool_result_payload(parsed_result)
                any_tools_this_run = True
                if not is_error:
                    self._record_consulted_refs(parsed_source_refs)
                    produced_artifact = self._record_delivered_artifact(parsed_result)
                    if produced_artifact is not None and self._goal_artifact_recorder is not None:
                        await asyncio.to_thread(
                            self._goal_artifact_recorder,
                            produced_artifact,
                        )

                # The pictures, or the reason there are none, belong to this
                # result. A message of their own would read as a new request.
                pictures: dict[str, Any] = {}
                if visual_verification_guidance is not None:
                    pictures = {IMAGES_NOTE_KEY: visual_verification_guidance}
                elif self._images_to_model and not is_error:
                    pictures = tool_images(parsed_result)

                # Record before announcing. A consumer that stops on the
                # tool_result event must already find that result in the
                # history: announcing first meant a stopped run lost the
                # very call the operator watched complete.
                history_content, bound_report = build_tool_history_content(
                    parsed_result,
                    result_str,
                    is_error=is_error,
                    llm_override=llm_override,
                    tool_name=tool_name,
                    tool_input=tool_input,
                    paged=tool.paged_collections() if tool is not None else None,
                    tool_budget_tokens=(tool.history_token_budget() if tool is not None else None),
                    tool_call_id=tool_call_id,
                )
                _log_stranded_collections(tool_name, bound_report)
                same_response_calls.store(
                    tool_name,
                    tool_input,
                    is_error=is_error,
                    llm_override=llm_override,
                    parsed_result=parsed_result,
                    result_str=result_str,
                    ui_result=bound_ui_tool_result(ui_result),
                )
                full_messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tool_call_id,
                        "content": history_content,
                        **pictures,
                    }
                )
                drop_older_images(full_messages)

                # Bounded at the emission point, which is also the only
                # source for the persisted copy: stream.py builds
                # ``research_events`` from this event's data, so one bound
                # covers both the live SSE frame and the message metadata
                # that reloads on every conversation open.
                yield AgentEvent(
                    type="tool_result",
                    data={
                        "tool": tool_name,
                        "tool_call_id": tool_call_id,
                        "is_error": is_error,
                        "result": bound_ui_tool_result(ui_result),
                    },
                )

            budget_context = goal_controller.take_budget_limit_context(latest_goal_state)
            if budget_context is not None:
                full_messages.append({"role": "user", "content": budget_context})
                continue

        yield AgentEvent(
            type="error",
            data={
                "message": f"Agent reached maximum iterations ({self._max_iterations})",
                "terminal_goal_status": "blocked",
            },
        )
        self.full_messages = full_messages


async def _close_stream(stream: Any) -> None:
    """Release a provider stream the loop stopped reading early.

    The session hands back either the provider's ``AsyncStream`` (``close``)
    or an async generator (``aclose``); both are coroutines. A failure here
    must not replace the collapse error the caller is about to emit.
    """

    close = getattr(stream, "aclose", None) or getattr(stream, "close", None)
    if close is None:
        return
    try:
        await close()
    except Exception as exc:  # noqa: BLE001 - best-effort release
        logger.warning("could not close an abandoned model stream: %s", exc)


def _approval_refusal_reason(decision: str) -> str:
    """What the model is told when an approval does not come back yes."""
    if decision == approvals.TIMEOUT:
        return (
            "The operator was asked to approve this change and did not "
            "answer in time, so it was not applied. Continue with work "
            "that does not need it, and say plainly what is still pending."
        )
    if decision == approvals.ABANDONED:
        return (
            "This change needs operator approval and nobody is watching "
            "the run, so it was not applied and asking again will not "
            "help. Do the parts of the task that need no approval, then "
            "report exactly which steps are waiting on a decision."
        )
    return (
        "The operator declined this change, so it was not applied. Do not "
        "retry the same call. Explain what you were trying to do and ask "
        "what they would prefer instead."
    )
