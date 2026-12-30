import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { apiFetch } from "@/api/client";
import { useResearchStream, type ChatMessage } from "@/hooks/useResearchStream";
import { defineSourceText, useI18n } from "@/lib/i18n";
import { decideApproval, type ApprovalChoice } from "@/modules/research-agent/approvalsApi";
import { extractAssistantText } from "@/modules/research-agent/ChatMessageModel";
import { submitPromptDuringRun } from "@/modules/research-agent/composerSteering";
import { materializeComposerAttachmentBatch } from "@/modules/research-agent/composerAttachmentUpload";
import {
  chatMessagesFromApiMessages,
  fileToAttachment,
} from "@/modules/research-agent/ResearchViewModel";
import type { APIMessage } from "@/modules/research-agent/researchMessageTypes";
import { dismissInputRequest, fetchPendingInputRequests } from "@/modules/setup/api";
import { useWaitingChat } from "@/modules/research-agent/useWaitingChat";
import { createWorkspaceConversationOnce } from "@/modules/research-agent/workspaceTabRequests";

import { appProgress, type AppProgress } from "./appProgress";

export interface LodgeBuild {
  /** "reading" until a reloaded page knows whether the run is still going. */
  phase: "reading" | "working" | "waiting";
  /** The whole conversation. What stopped the last turn is in `failed`, not here. */
  messages: ChatMessage[];
  /** The last thing it said, and whether its turn failed instead. */
  said: string;
  failed: string | null;
  /** The page lost Lodge and is trying to rejoin by itself. */
  reconnecting: boolean;
  /** An update cut it off, and it is about to carry on by itself. */
  updated: boolean;
  /** It is waiting for an OK, which is given in the conversation. */
  approval: boolean;
  /** What it is doing with the app, once there is one. */
  app: AppProgress;
  start: (goal: string, files: File[]) => Promise<string>;
  /** Picks a stopped build up again: rejoins it if it is still going. */
  resume: () => Promise<void>;
  /** Stops what it is waiting on and hands it these files instead. */
  replyWithFiles: (text: string, files: File[]) => Promise<void>;
  reply: (text: string) => Promise<void>;
  decide: (requestId: string, choice: ApprovalChoice) => Promise<void>;
}

const RECONNECT_MS = 3_000;
/** What it waits for from the person. Everything else ends without them. */
const FROM_THE_PERSON = new Set(["input_request", "operation_run"]);

/** Runs the AI inside Lodge from the first-run page, in an ordinary chat, so
 * the person finds the same conversation in Lodge afterwards. */
export function useLodgeBuild(
  projectId: string,
  conversationId: string | null,
  live: boolean,
): LodgeBuild {
  const {
    messages,
    isStreaming,
    startResearch,
    stopResearch,
    reattachToRun,
    appendSteeringMessage,
    setMessages,
  } = useResearchStream();
  const { t: i18nT } = useI18n();
  const opened = useRef<string | null>(null);
  // Between stopping its turn and starting the one with the files, it is not the person's turn.
  const [handingOver, setHandingOver] = useState(false);
  const [reading, setReading] = useState(live && conversationId !== null);

  /** Shows the saved chat and follows its run to the end; false when none is going. */
  const reopen = useCallback(
    async (chat: string) => {
      const transcript = await apiFetch<APIMessage[]>(`/research/conversations/${chat}`);
      setMessages(chatMessagesFromApiMessages(transcript));
      return reattachToRun(chat);
    },
    [reattachToRun, setMessages],
  );

  // A reload lands here with a chat that may still be working.
  useEffect(() => {
    if (!live || !conversationId || opened.current === conversationId) return;
    opened.current = conversationId;
    setReading(true);
    reopen(conversationId)
      .catch(() => undefined)
      .finally(() => setReading(false));
  }, [conversationId, live, reopen]);

  const send = useCallback(
    async (text: string, chat: string, files: File[]) => {
      const { attachments, failed } = await materializeComposerAttachmentBatch({
        attachments: files.map(fileToAttachment),
        projectId,
        conversationId: chat,
        updateAttachment: () => undefined,
      });
      if (failed) throw new Error(defineSourceText("That file could not be added. Try again."));
      void startResearch(text, projectId, chat, {
        attachments,
        attachmentAssetIds: attachments
          .map((attachment) => attachment.asset?.id)
          .filter((value): value is string => Boolean(value)),
      });
    },
    [projectId, startResearch],
  );

  const start = useCallback(
    async (goal: string, files: File[]) => {
      const { id } = await createWorkspaceConversationOnce(projectId, true);
      opened.current = id;
      setMessages([]);
      await send(goal, id, files);
      return id;
    },
    [projectId, send, setMessages],
  );

  const reply = useCallback(
    async (text: string) => {
      const chat = conversationId ?? opened.current;
      if (!chat) return;
      if (!isStreaming) return send(text, chat, []);
      await submitPromptDuringRun({
        conversationId: chat,
        text,
        textOnly: true,
        onSteered: appendSteeringMessage,
        enqueueLocally: () => void send(text, chat, []),
      });
    },
    [appendSteeringMessage, conversationId, isStreaming, send],
  );

  const replyWithFiles = useCallback(
    async (text: string, files: File[]) => {
      const chat = conversationId ?? opened.current;
      if (!chat) return;
      setHandingOver(true);
      try {
        if (isStreaming) await stopResearch();
        const open = await fetchPendingInputRequests(projectId);
        await Promise.all(
          open
            .filter((request) => request.conversation_id === chat && request.kind === "connect")
            .map((request) => dismissInputRequest(projectId, request.id)),
        );
        await send(text, chat, files);
      } finally {
        setHandingOver(false);
      }
    },
    [conversationId, isStreaming, projectId, send, stopResearch],
  );

  const resume = useCallback(async () => {
    const chat = conversationId ?? opened.current;
    if (!chat) return;
    if (!(await reopen(chat))) await send(i18nT("Keep going from where you stopped."), chat, []);
  }, [conversationId, i18nT, reopen, send]);

  const decide = useCallback(
    async (requestId: string, choice: ApprovalChoice) => {
      const chat = conversationId ?? opened.current;
      if (!chat) return;
      await decideApproval(chat, requestId, choice);
      setMessages((current) =>
        current.map((message) => ({
          ...message,
          blocks: message.blocks.map((block) =>
            block.type === "approval" && block.requestId === requestId
              ? { ...block, decision: choice }
              : block,
          ),
        })),
      );
    },
    [conversationId, setMessages],
  );

  const turns = messages.filter((message) => message.role === "assistant");
  const last = turns.at(-1);
  // While a turn has not spoken yet, what it said before still stands.
  const spoken = turns.findLast((turn) => extractAssistantText(turn));
  const texts = spoken?.blocks.filter((block) => block.type === "text" && block.text.trim()) ?? [];
  const lastText = texts.at(-1);
  // Its running commentary comes first; the last thing it wrote is the reply.
  const said = lastText?.type === "text" ? lastText.text.trim() : "";
  const block = last?.blocks.findLast((item) => item.type === "error");
  const error = !isStreaming && block?.type === "error" ? block : null;
  const shown = useMemo(
    () =>
      error
        ? messages.map((message) =>
            message === last
              ? { ...message, blocks: message.blocks.filter((item) => item !== error) }
              : message,
          )
        : messages,
    [error, last, messages],
  );

  // The run goes on without this page, so a lost connection only needs rejoining.
  // Once Lodge says no run is going, the build has stopped and the person decides.
  const [ended, setEnded] = useState(false);
  useEffect(() => {
    if (isStreaming) setEnded(false);
  }, [isStreaming]);
  const dropped = error?.kind === "network" && !ended;
  const chat = conversationId ?? opened.current;
  useEffect(() => {
    if (!live || !dropped || !chat) return;
    let trying = false;
    const timer = window.setInterval(() => {
      if (trying) return;
      trying = true;
      reopen(chat)
        .then((joined) => {
          if (!joined) setEnded(true);
        })
        .catch(() => undefined)
        .finally(() => {
          trying = false;
        });
    }, RECONNECT_MS);
    return () => window.clearInterval(timer);
  }, [chat, dropped, live, reopen]);

  // Its turn ended, but Lodge starts the next one by itself, so it is still at work.
  const waitingFor = useWaitingChat({
    conversationId: live && !handingOver ? chat : null,
    isStreaming,
    reattachToRun,
    setMessages,
  });
  // Until Lodge says so either way, it is not the person's turn yet.
  const carriesOn = waitingFor !== null && !FROM_THE_PERSON.has(waitingFor ?? "");

  const approval = last?.blocks.findLast(
    (block) => block.type === "approval" && block.decision === null,
  );
  return {
    messages: shown,
    phase: isStreaming || handingOver || carriesOn ? "working" : reading ? "reading" : "waiting",
    said,
    reconnecting: dropped && !carriesOn,
    failed: carriesOn ? null : (error?.message ?? null),
    app: appProgress(last),
    updated: waitingFor === "lodge_update",
    approval: isStreaming && approval !== undefined,
    start,
    reply,
    replyWithFiles,
    resume,
    decide,
  };
}
