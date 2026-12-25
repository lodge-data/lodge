import type { LocalizedText } from "@/lib/i18n";
import { useState } from "react";

import type { ApprovalDecision } from "@/hooks/useResearchStream";
import { defineText, useI18n } from "@/lib/i18n";

/**
 * The agent is blocked asking permission to make a change.
 *
 * Deliberately not a modal. The prompt belongs inline in the transcript,
 * next to the reasoning that led to it, and it stays there after it is
 * answered: what the operator was shown when they approved a write is
 * the audit trail for that write. A modal would take the context away at
 * exactly the moment it is needed and leave nothing behind afterwards.
 */

interface ApprovalPromptCardProps {
  requestId: string;
  tool: string;
  summary: string;
  details: { label: string; value: string }[];
  reversible: boolean;
  /** Null while the prompt is live; set once answered or timed out. */
  decision: ApprovalDecision | null;
  onDecide: (
    requestId: string,
    decision: "approve_once" | "approve_session" | "deny",
  ) => Promise<void>;
}

const SETTLED_LABEL: Record<ApprovalDecision, LocalizedText> = {
  approve_once: defineText("Approved"),
  approve_session: defineText("Approved for this run"),
  deny: defineText("Declined"),
  timeout: defineText("Expired without an answer"),
  abandoned: defineText("No answer recorded"),
  unavailable: defineText("Status unavailable"),
};

const SETTLED_TONE: Record<ApprovalDecision, string> = {
  approve_once: "text-green-600 dark:text-green-400",
  approve_session: "text-green-600 dark:text-green-400",
  deny: "text-muted-foreground",
  timeout: "text-amber-600 dark:text-amber-400",
  abandoned: "text-muted-foreground",
  unavailable: "text-muted-foreground",
};

export function ApprovalPromptCard({
  requestId,
  tool,
  summary,
  details,
  reversible,
  decision,
  onDecide,
}: ApprovalPromptCardProps) {
  const { t: i18nT } = useI18n();
  const [submitting, setSubmitting] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);

  const decide = async (next: "approve_once" | "approve_session" | "deny") => {
    if (submitting || decision) return;
    setSubmitting(next);
    setFailed(false);
    try {
      await onDecide(requestId, next);
      // The card settles from the server's approval_resolved event, not
      // here. If the answer landed but the event never arrives, a stuck
      // spinner is a truer signal than a card that claims success the
      // agent never acted on.
    } catch {
      setFailed(true);
      setSubmitting(null);
    }
  };

  return (
    <div
      className={`rounded-xl border text-xs ${
        decision
          ? "border-border/70 bg-muted/20"
          : "border-amber-500/40 bg-amber-500/[0.04]"
      }`}
    >
      <div className="flex items-start justify-between gap-3 px-3 py-2">
        <div className="min-w-0">
          <div className="font-medium text-foreground">{summary}</div>
          <div className="mt-0.5 text-caption text-muted-foreground">
            {tool}
            {!reversible && (
              <span className="ml-2 text-amber-600 dark:text-amber-400">
                {i18nT("cannot be undone")}
              </span>
            )}
          </div>
        </div>
        {decision && (
          <span className={`shrink-0 text-caption ${SETTLED_TONE[decision]}`}>
            {i18nT(SETTLED_LABEL[decision])}
          </span>
        )}
      </div>

      {details.length > 0 && (
        <dl className="max-h-48 overflow-y-auto border-t px-3 py-2">
          {details.map((detail) => (
            <div key={detail.label} className="flex gap-3 py-0.5">
              <dt className="w-28 shrink-0 text-caption uppercase tracking-wide text-muted-foreground">
                {detail.label}
              </dt>
              {/* Values can be a full SQL statement; wrap and scroll
                  rather than truncate, since the point of the prompt is
                  seeing exactly what will run. */}
              <dd className="min-w-0 flex-1 whitespace-pre-wrap break-words font-mono text-caption text-foreground">
                {detail.value}
              </dd>
            </div>
          ))}
        </dl>
      )}

      {!decision && (
        <div className="flex items-center gap-2 border-t px-3 py-2">
          <button
            type="button"
            onClick={() => decide("approve_once")}
            disabled={submitting !== null}
            className="rounded bg-foreground px-2 py-1 text-caption font-medium text-background disabled:opacity-50"
          >
            {submitting === "approve_once"
              ? i18nT("Approving...")
              : i18nT("Approve")}
          </button>
          <button
            type="button"
            onClick={() => decide("approve_session")}
            disabled={submitting !== null}
            className="rounded border px-2 py-1 text-caption disabled:opacity-50"
          >
            {submitting === "approve_session"
              ? i18nT("Approving...")
              : i18nT("Approve for this run")}
          </button>
          <button
            type="button"
            onClick={() => decide("deny")}
            disabled={submitting !== null}
            className="rounded border px-2 py-1 text-caption disabled:opacity-50"
          >
            {submitting === "deny" ? i18nT("Declining...") : i18nT("Decline")}
          </button>
          {failed && (
            <span className="text-caption text-red-600 dark:text-red-400">
              {i18nT("Could not record that. The prompt may have expired.")}
            </span>
          )}
        </div>
      )}
    </div>
  );
}
