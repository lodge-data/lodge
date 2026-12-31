import { useCallback, useEffect, useRef, useState } from "react";

import {
  deliverSteering,
  placeSteeringMessage,
} from "@/modules/research-agent/steeringPlacement";
import { abortableWait } from "@/lib/abortableWait";
import { createClientId } from "@/lib/clientId";
import { fetchPendingApprovals } from "@/modules/research-agent/approvalsApi";
import { submitPromptDuringRun } from "@/modules/research-agent/composerSteering";
import {
  describeCaughtStreamError,
  streamStartError,
} from "@/modules/research-agent/streamErrorModel";

import {
  pumpResearchStream,
  type ResearchStreamContext,
} from "./researchStreamPump";
import type { ChatMessage, ContentBlock } from "./researchStreamTypes";
import { waitForCheckpointContinuation } from "./researchCheckpointContinuation";
import { appendStreamFailure, settleRefusedTurn } from "./researchStreamRefusal";
import {
  findLiveRun,
  isAbortError,
  isDroppedStream,
  recoverDroppedRun,
  type LiveRun,
} from "./researchStreamRecovery";
import { chatMessagesFromApiMessages } from "@/modules/research-agent/ResearchViewModel";
import { apiFetchStream } from "@/api/client";
import {
  HELD_BRANCH_LIMIT_MS,
  HELD_BRANCH_RETRY_MS,
  isHeldBranch,
  requestResearchStream,
  type StartResearchOptions,
} from "./researchStreamRequest";
import {
  confirmResearchRunStopped,
  ResearchStopDelayedError,
} from "./researchStop";


export type {
  ApprovalDecider,
  ApprovalDecision,
  ChatMessage,
  CitedSourceRef,
  ClaimCitation,
  ClaimCitationSource,
  ContentBlock,
  SteeringState,
} from "./researchStreamTypes";

/** A reconnected stream that lasted this long worked, so the next drop is a
 *  new one and is answered straight away. */
const SETTLED_STREAM_MS = 5_000;

/** The longest wait between reconnects whose streams break straight away. */
const MAX_RECONNECT_PAUSE_MS = 15_000;

export function useResearchStream() {
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [isStreaming, setIsStreaming] = useState(false);
  const [isStopping, setIsStopping] = useState(false);
  const [conversationId, setConversationId] = useState<string | null>(null);
  const [streamEndReason, setStreamEndReason] = useState<string | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  // Conversation id of the run currently streaming, mirrored in a ref so
  // stopResearch (a []-deps callback) can hit the backend cancel endpoint
  // without a stale closure. Kept in sync with the state below.
  const activeConvIdRef = useRef<string | null>(null);
  useEffect(() => {
    activeConvIdRef.current = conversationId;
  }, [conversationId]);
  // A followed run is only watched here, so leaving the page stops watching.
  // Left open, each stream keeps one of the organization's request slots.
  const tailRef = useRef<AbortController | null>(null);
  useEffect(() => () => tailRef.current?.abort(), []);
  const onScreenRef = useRef(true);
  useEffect(() => {
    onScreenRef.current = true;
    return () => {
      onScreenRef.current = false;
    };
  }, []);

  const tailAttachedRun = useCallback(
    async (
      convId: string,
      response: Response,
      assistantId: string = createClientId(),
    ): Promise<boolean> => {
      if (!response.body) return false;
      activeConvIdRef.current = convId;
      setMessages((prev) => [
        ...prev,
        { id: assistantId, role: "assistant", blocks: [] },
      ]);

      const pending = await fetchPendingApprovals(convId).catch(() => []);
      const seeded: ContentBlock[] = pending.map((request) => ({
        type: "approval",
        requestId: request.request_id,
        tool: request.tool,
        summary: request.reason,
        subject: request.subject,
        details: request.details,
        reversible: request.reversible,
        decision: null,
      }));
      if (seeded.length > 0) {
        setMessages((prev) =>
          prev.map((m) =>
            m.id === assistantId ? { ...m, blocks: [...seeded] } : m,
          ),
        );
      }

      const ctx: ResearchStreamContext = {
        currentAssistantId: assistantId,
        optimisticUserId: null,
        blocks: seeded,
        activeTextBlock: null,
        setMessages,
        setConversationId,
        setStreamEndReason,
        deliverSteering,
      };
      await pumpResearchStream(response.body, ctx);
      return ctx.continuationPending === true;
    },
    [],
  );

  const followCheckpointContinuations = useCallback(
    async (convId: string): Promise<void> => {
      const controller = abortRef.current;
      if (controller === null) return;
      while (!controller.signal.aborted) {
        const response = await waitForCheckpointContinuation(
          convId,
          controller.signal,
        );
        if (response === null) return;
        setStreamEndReason(null);
        if (!(await tailAttachedRun(convId, response))) return;
      }
    },
    [tailAttachedRun],
  );

  /** Tail an attached run, then any checkpoint continuations that follow it. */
  const tailRunToEnd = useCallback(
    async (convId: string, response: Response, assistantId?: string) => {
      if (await tailAttachedRun(convId, response, assistantId)) {
        await followCheckpointContinuations(convId);
      }
    },
    [followCheckpointContinuations, tailAttachedRun],
  );

  /** A tailed run's stream failed. When it dropped (a replica restart, a
   *  network blip), reconnect: show the saved transcript and tail the run if
   *  it is still going, or just the saved transcript once it has ended. Any
   *  other failure, or a server that stays unreachable, is shown on the turn. */
  const settleDroppedTail = useCallback(
    async (convId: string, assistantId: string, err: unknown): Promise<void> => {
      const controller = abortRef.current;
      let failedTurnId = assistantId;
      let failure = err;
      try {
        // As long as the server says the run is going, a drop is not worth
        // reporting: the run is followed until it ends or cannot be reached.
        let brokeAtOnce = 0;
        while (controller !== null && isDroppedStream(failure)) {
          if (brokeAtOnce > 0) {
            await abortableWait(
              Math.min(1_000 * 2 ** (brokeAtOnce - 1), MAX_RECONNECT_PAUSE_MS),
              controller.signal,
            );
          }
          const recovery = await recoverDroppedRun(convId, controller.signal);
          if (recovery === null) break;
          setMessages(chatMessagesFromApiMessages(recovery.transcript));
          if (recovery.kind === "ended") return;
          setStreamEndReason(null);
          failedTurnId = createClientId();
          const reconnectedAt = Date.now();
          try {
            await tailRunToEnd(convId, recovery.stream, failedTurnId);
            return;
          } catch (tailErr) {
            failure = tailErr;
            brokeAtOnce =
              Date.now() - reconnectedAt >= SETTLED_STREAM_MS ? 0 : brokeAtOnce + 1;
          }
        }
      } catch (recoveryErr) {
        if (isAbortError(recoveryErr)) return;
        throw recoveryErr;
      }
      if (isAbortError(failure)) return;
      setMessages((prev) => appendStreamFailure(prev, failedTurnId, failure));
    },
    [tailRunToEnd],
  );

  /** Render a steering interjection the moment the steer endpoint accepts it.
   *  Placement lives in ``steeringPlacement`` so the chat panel's notion of
   *  which bubble is streaming cannot drift away from it. */
  const appendSteeringMessage = useCallback((text: string) => {
    const steeringMsg: ChatMessage = {
      id: createClientId(),
      role: "user",
      blocks: [{ type: "text", text }],
      steering: "sent",
    };
    setMessages((prev) => placeSteeringMessage(prev, steeringMsg));
  }, []);

  /** A new message met a run already going in its conversation, such as one
   *  that started by itself when background work finished. Show that run and hand it the message. */
  const joinLiveRun = useCallback(
    async (
      convId: string,
      live: LiveRun,
      question: string,
      options: StartResearchOptions | undefined,
    ): Promise<void> => {
      setMessages(chatMessagesFromApiMessages(live.transcript));
      if (options?.suppressUserMessage !== true) {
        void submitPromptDuringRun({
          conversationId: convId,
          text: question,
          textOnly: !options?.attachmentAssetIds?.length,
          onSteered: appendSteeringMessage,
          enqueueLocally: () => options?.queueForLater?.(),
        });
      }
      const assistantId = createClientId();
      try {
        await tailRunToEnd(convId, live.stream, assistantId);
      } catch (err) {
        await settleDroppedTail(convId, assistantId, err);
      }
    },
    [appendSteeringMessage, settleDroppedTail, tailRunToEnd],
  );

  const startResearch = useCallback(
    async (
      question: string,
      projectId: string,
      existingConvId?: string,
      options?: StartResearchOptions,
    ) => {
      setIsStreaming(true);
      setStreamEndReason(null);
      abortRef.current = new AbortController();
      // Stop target before the conversation event resolves a new id.
      activeConvIdRef.current = existingConvId || conversationId;

      const assistantMsg: ChatMessage = {
        id: createClientId(),
        role: "assistant",
        blocks: [],
      };
      // The client-side id of the user turn, until the `user_message` SSE
      // event swaps in the authoritative DB id.
      const optimisticUserId = options?.suppressUserMessage ? null : createClientId();
      setMessages((prev) => {
        if (optimisticUserId === null) return [...prev, assistantMsg];
        const userMsg: ChatMessage = {
          id: optimisticUserId,
          role: "user",
          blocks: [{ type: "text", text: options?.displayText ?? question }],
          attachments: options?.attachments ?? [],
        };
        return [...prev, userMsg, assistantMsg];
      });
      // The pump reassigns the id fields as the DB-id swaps arrive, so the
      // catch path below reads the latest ones from here.
      const ctx: ResearchStreamContext = {
        currentAssistantId: assistantMsg.id,
        optimisticUserId,
        blocks: [],
        activeTextBlock: null,
        setMessages,
        setConversationId: (id) => {
          activeConvIdRef.current = id;
          setConversationId(id);
        },
        setStreamEndReason,
        deliverSteering,
      };

      try {
        const { signal } = abortRef.current;
        const send = () =>
          requestResearchStream(question, projectId, activeConvIdRef.current, options, signal);
        let response = await send();
        // The agent can end a turn to wait for its branch to merge, which is
        // when a waiting message is sent. Hold the message until the merge is
        // done: the agent carries on, or the page moves to another branch.
        const heldUntil = Date.now() + HELD_BRANCH_LIMIT_MS;
        while (Date.now() < heldUntil && (await isHeldBranch(response))) {
          await abortableWait(HELD_BRANCH_RETRY_MS, signal);
          if (!onScreenRef.current && options?.queueForLater) {
            options.queueForLater();
            return;
          }
          const heldConvId = activeConvIdRef.current;
          const resumed = heldConvId ? await findLiveRun(heldConvId, signal) : null;
          if (heldConvId && resumed) {
            await joinLiveRun(heldConvId, resumed, question, options);
            return;
          }
          response = await send();
        }

        if (!response.ok || !response.body) {
          const refusal = await streamStartError(response);
          const convId = activeConvIdRef.current;
          const live =
            response.status === 409 && convId
              ? await findLiveRun(convId, signal)
              : null;
          if (convId === null || live === null) throw refusal;
          await joinLiveRun(convId, live, question, options);
          return;
        }

        await pumpResearchStream(response.body, ctx);
        if (ctx.continuationPending && activeConvIdRef.current) {
          await followCheckpointContinuations(activeConvIdRef.current);
        }
      } catch (err) {
        if (isAbortError(err)) return;
        if (ctx.optimisticUserId) {
          // The server refused the turn before saving the question, so
          // there is no stored turn to resume or rewind.
          const refusal = describeCaughtStreamError(
            err instanceof Error ? err : new Error(String(err)),
          );
          const turn = { userId: ctx.optimisticUserId, assistantId: ctx.currentAssistantId };
          setMessages((prev) => settleRefusedTurn(prev, turn, refusal));
        } else if (activeConvIdRef.current) {
          // The server holds the turn, so the run may have outlived the
          // connection: reconnect before reporting anything.
          await settleDroppedTail(activeConvIdRef.current, ctx.currentAssistantId, err);
        } else {
          setMessages((prev) => appendStreamFailure(prev, ctx.currentAssistantId, err));
        }
      } finally {
        setIsStreaming(false);
        setIsStopping(false);
      }
    },
    [conversationId, followCheckpointContinuations, joinLiveRun, settleDroppedTail],
  );

  const stopResearch = useCallback(async (): Promise<void> => {
    const convId = activeConvIdRef.current;
    if (!convId) {
      abortRef.current?.abort();
      setIsStreaming(false);
      return;
    }
    setIsStopping(true);
    let stopStillPending = false;
    try {
      await confirmResearchRunStopped(convId);
      abortRef.current?.abort();
      setIsStreaming(false);
    } catch (error) {
      stopStillPending = error instanceof ResearchStopDelayedError;
      throw error;
    } finally {
      if (!stopStillPending) {
        setIsStopping(false);
      }
    }
  }, []);

  /** After a reload, tail a run that survived the disconnect. Returns
   *  true when a live run was reattached, false when none was active
   *  (the caller then just keeps the persisted transcript). The run
   *  itself ran to completion server-side regardless. ``onAttached`` runs
   *  as the chat starts streaming, before the run is followed to its end. */
  const reattachToRun = useCallback(
    async (convId: string, onAttached?: () => void): Promise<boolean> => {
      const controller = new AbortController();
      tailRef.current?.abort();
      tailRef.current = controller;
      let response: Response;
      try {
        response = await apiFetchStream(`/research/stream/${convId}/attach`, {
          signal: controller.signal,
        });
      } catch {
        return false;
      }
      if (response.status === 404 || !response.ok || !response.body) {
        return false;
      }

      setIsStreaming(true);
      onAttached?.();
      setStreamEndReason(null);
      // Mirror the reattached conversation id into the ref so stopResearch can
      // target the right cancel endpoint after a reload (otherwise the ref is
      // stale/null and Stop silently only aborts the SSE viewer).
      activeConvIdRef.current = convId;
      abortRef.current = controller;
      const assistantId = createClientId();
      try {
        await tailRunToEnd(convId, response, assistantId);
      } catch (err) {
        await settleDroppedTail(convId, assistantId, err);
      } finally {
        setIsStreaming(false);
        setIsStopping(false);
      }
      return true;
    },
    [settleDroppedTail, tailRunToEnd],
  );

  const clearMessages = useCallback(() => {
    setMessages([]);
    setConversationId(null);
  }, []);

  return {
    messages,
    isStreaming,
    isStopping,
    conversationId,
    streamEndReason,
    startResearch,
    stopResearch,
    reattachToRun,
    appendSteeringMessage,
    clearMessages,
    setMessages,
    setConversationId,
  };
}
