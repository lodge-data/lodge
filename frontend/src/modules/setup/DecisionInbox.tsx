import { useCallback, useEffect, useRef, useState } from "react";

import { Skeleton } from "@/components/ui/skeleton";
import { Button } from "@/components/ui/button";
import { useProjectEntitlements } from "@/hooks/useProjectEntitlements";
import { defineSourceText, useI18n } from "@/lib/i18n";
import {
  fetchInputRequest,
  fetchPendingInputRequests,
  type InputRequest,
} from "./api";
import { DecisionCard } from "./DecisionCard";

const POLL_MS = 15_000;
const CHAT_POLL_MS = 2_000;

interface DecisionInboxProps {
  projectId: string;
  /** The card a notification pointed at (`?request=<id>`). */
  focusId: string | null;
  seatsLeft: number | null;
  /** Only the cards this chat's AI asked, checked often because it is waiting. */
  conversationId?: string;
  /** Fires after any card is answered or dismissed. */
  onChanged: () => void;
}

/** Cards agents are waiting on, newest first, at the top of the setup page. */
export function DecisionInbox({
  projectId,
  focusId,
  seatsLeft,
  conversationId,
  onChanged,
}: DecisionInboxProps) {
  const { t: i18nT } = useI18n();
  const canAnswer = useProjectEntitlements(projectId).has("agent.tool.write");
  const [requests, setRequests] = useState<InputRequest[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [focused, setFocused] = useState<InputRequest | null>(null);
  // Cards the person is still working with after deciding, such as an approved
  // access change they are checking. The poll no longer returns them.
  const [held, setHeld] = useState<InputRequest[]>([]);
  const scrolledFor = useRef<string | null>(null);

  const load = useCallback(
    (signal?: AbortSignal) =>
      fetchPendingInputRequests(projectId, signal)
        .then((rows) => {
          if (signal?.aborted) return;
          setError(null);
          setRequests(
            conversationId
              ? rows.filter((row) => row.conversation_id === conversationId)
              : rows,
          );
        })
        .catch((cause: unknown) => {
          if (signal?.aborted) return;
          setError(
            cause instanceof Error
              ? cause.message
              : defineSourceText("Failed to load questions"),
          );
          setRequests((current) => current ?? []);
        }),
    [conversationId, projectId],
  );

  useEffect(() => {
    setRequests(null);
    const controller = new AbortController();
    void load(controller.signal);
    const timer = window.setInterval(() => {
      if (!document.hidden) void load(controller.signal);
    }, conversationId ? CHAT_POLL_MS : POLL_MS);
    return () => {
      controller.abort();
      window.clearInterval(timer);
    };
  }, [conversationId, load]);

  // A notification can point at a card that was answered elsewhere. Say so
  // instead of leaving the link looking broken.
  const loaded = requests !== null;
  const focusIsPending =
    requests?.some((request) => request.id === focusId) ?? false;
  useEffect(() => {
    setFocused(null);
    if (!focusId || !loaded || focusIsPending) return;
    const controller = new AbortController();
    fetchInputRequest(projectId, focusId, controller.signal)
      .then((request) => {
        if (!controller.signal.aborted) setFocused(request);
      })
      .catch(() => undefined);
    return () => controller.abort();
  }, [focusId, projectId, loaded, focusIsPending]);

  useEffect(() => {
    if (!focusId || requests === null || scrolledFor.current === focusId)
      return;
    const node = document.getElementById(`input-request-${focusId}`);
    if (!node) return;
    scrolledFor.current = focusId;
    node.scrollIntoView({ block: "center", behavior: "smooth" });
  }, [focusId, requests]);

  const resolved = useCallback(
    (request: InputRequest) => {
      setRequests((current) =>
        (current ?? []).filter((item) => item.id !== request.id),
      );
      setHeld((current) => current.filter((item) => item.id !== request.id));
      onChanged();
    },
    [onChanged],
  );

  const hold = useCallback((request: InputRequest) => {
    setHeld((current) =>
      current.some((item) => item.id === request.id)
        ? current
        : [...current, request],
    );
  }, []);

  if (requests === null) {
    return (
      <div role="status" aria-label={i18nT("Loading questions")}>
        <Skeleton className="h-24 w-full" />
      </div>
    );
  }

  const settledNote =
    focused && focused.status !== "pending"
      ? focused.status === "answered"
        ? i18nT("That question was already answered.")
        : i18nT("That question was dismissed.")
      : null;

  const shown = [
    ...held.filter(
      (item) => !requests.some((request) => request.id === item.id),
    ),
    ...requests,
  ];
  if (shown.length === 0 && !error && !settledNote) return null;

  return (
    <section
      aria-label={i18nT("Waiting on you")}
      className="flex min-w-0 flex-col gap-2"
      data-testid="decision-inbox"
    >
      <div className="flex min-w-0 items-center gap-2">
        <h2 className="text-label font-medium text-muted-foreground">
          {i18nT("Waiting on you")}
        </h2>
        <span className="rounded-full bg-foreground/[0.08] px-1.5 py-0.5 text-caption font-semibold tabular-nums text-foreground">
          {requests.length}
        </span>
      </div>
      {settledNote ? (
        <p role="status" className="text-xs text-muted-foreground">
          {settledNote}
        </p>
      ) : null}
      {error ? (
        <div className="flex items-center gap-2 text-xs text-destructive">
          <span role="alert" className="min-w-0 break-words">
            {error}
          </span>
          <Button
            size="xs"
            variant="outline"
            onClick={() => void load()}
            className="rounded-md"
          >
            {i18nT("Try again")}
          </Button>
        </div>
      ) : null}
      {shown.length > 0 ? (
        <div className="divide-y divide-border/70 overflow-hidden rounded-lg border border-border bg-card">
          {shown.map((request) => (
            <DecisionCard
              key={request.id}
              projectId={projectId}
              request={request}
              highlighted={request.id === focusId}
              seatsLeft={seatsLeft}
              canAnswer={canAnswer}
              onResolved={resolved}
              onHold={hold}
            />
          ))}
        </div>
      ) : null}
    </section>
  );
}
