import {
  useCallback,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";
import { IconChevronDown, IconChevronRight } from "@tabler/icons-react";

import { Button } from "@/components/ui/button";
import { Pill } from "@/components/ui/pill";
import type { PillTone } from "@/components/ui/pill-tones";
import { ErrorNote } from "@/components/ui/section";
import { defineSourceText as i18nT } from "@/lib/i18n";
import { cn } from "@/lib/utils";
import { EmptyLine } from "../jobDisplay";
import { formatWhen } from "../jobStatus";
import { messageOf, type AccessContext } from "../api";
import { fetchChanges, type AccessChange } from "./api";
import { AccessChangeReview } from "./AccessChangeReview";
import { LiveAccess } from "./LiveAccess";

function rowStatus(status: AccessChange["status"]): {
  label: string;
  tone: PillTone;
} {
  if (status === "pending")
    return { label: i18nT("Pending approval"), tone: "warn" };
  if (status === "applied") return { label: i18nT("Applied"), tone: "good" };
  if (status === "reverted")
    return { label: i18nT("Reverted"), tone: "neutral" };
  return { label: i18nT("Rejected"), tone: "neutral" };
}

function ChangeRow({
  context,
  change,
  open,
  onToggle,
  canDecide,
  canCheck,
  onDecided,
}: {
  context: AccessContext;
  change: AccessChange;
  open: boolean;
  onToggle: () => void;
  canDecide: boolean;
  canCheck: boolean;
  onDecided: () => void;
}) {
  const status = rowStatus(change.status);
  const muted = change.status === "rejected";
  return (
    <li
      className="flex min-w-0 flex-col"
      data-testid="access-change-row"
      data-status={change.status}
    >
      <button
        type="button"
        aria-expanded={open}
        onClick={onToggle}
        className={cn(
          "flex min-w-0 items-center justify-between gap-3 px-3.5 py-2.5 text-left transition-colors hover:bg-surface-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring",
          muted && "opacity-75",
        )}
      >
        <span className="flex min-w-0 flex-wrap items-center gap-2">
          <Pill tone={status.tone}>{status.label}</Pill>
          <span className="min-w-0 break-words text-meta font-medium text-foreground">
            {change.title}
          </span>
        </span>
        <span className="flex shrink-0 items-center gap-2 text-caption text-muted-foreground">
          <span>{formatWhen(change.created_at)}</span>
          {open ? (
            <IconChevronDown size={14} aria-hidden />
          ) : (
            <IconChevronRight size={14} aria-hidden />
          )}
        </span>
      </button>
      {open ? (
        <div className="border-t border-border/60 bg-surface-sunken/40 px-3.5 py-3">
          <AccessChangeReview
            context={context}
            changeId={change.id}
            canDecide={canDecide}
            canCheck={canCheck}
            showStatus={false}
            onDecided={onDecided}
          />
        </div>
      ) : null}
    </li>
  );
}

/**
 * Drafted access changes: the ones waiting for a decision first and open, then
 * whatever else needs a person (``children``), then the history with its
 * confirmation and revert. Optionally includes the standing LiveAccess summary.
 */
export function WhoSeesWhat({
  context,
  canDecide,
  canCheck,
  showLiveAccess = true,
  onPendingCountChange,
  children,
}: {
  context: AccessContext;
  canDecide: boolean;
  canCheck: boolean;
  showLiveAccess?: boolean;
  onPendingCountChange?: (count: number) => void;
  /** Other things waiting for a person, shown between what is pending and the history. */
  children?: ReactNode;
}) {
  const [changes, setChanges] = useState<AccessChange[] | null>(null);
  const [error, setError] = useState("");
  // Undefined until the person opens or closes one: the first pending is open.
  const [chosen, setChosen] = useState<string | null | undefined>(undefined);
  const [showRejected, setShowRejected] = useState(false);
  // Decided on this visit: they stay where they were, so nothing jumps away.
  const [decided, setDecided] = useState<ReadonlySet<string>>(new Set());

  const load = useCallback(() => {
    fetchChanges(context)
      .then((data) => {
        setChanges(data.change_sets);
        setError("");
      })
      .catch((cause: unknown) => setError(messageOf(cause)));
  }, [context]);
  useEffect(load, [load]);

  const pendingCount = (changes ?? []).filter(
    (item) => item.status === "pending",
  ).length;
  useEffect(() => {
    if (changes !== null) onPendingCountChange?.(pendingCount);
  }, [changes, pendingCount, onPendingCountChange]);

  const { waiting, history, rejected } = useMemo(() => {
    const list = changes ?? [];
    const first = list.filter(
      (item) => item.status === "pending" || decided.has(item.id),
    );
    const rest = list.filter((item) => !first.includes(item));
    return {
      waiting: first,
      history: rest.filter((item) => item.status !== "rejected"),
      rejected: rest.filter((item) => item.status === "rejected"),
    };
  }, [changes, decided]);
  const open = chosen === undefined ? (waiting[0]?.id ?? null) : chosen;

  const rows = (items: AccessChange[]) => (
    // Not clipped, so an open change can keep its decision in view.
    <ul className="divide-y divide-border/70 rounded-lg border border-border bg-card">
      {items.map((change) => (
        <ChangeRow
          key={change.id}
          context={context}
          change={change}
          open={open === change.id}
          onToggle={() => setChosen(open === change.id ? null : change.id)}
          canDecide={canDecide}
          canCheck={canCheck}
          onDecided={() => {
            setDecided((current) => new Set(current).add(change.id));
            setChosen(change.id);
            load();
          }}
        />
      ))}
    </ul>
  );

  return (
    <div className="flex min-h-0 flex-1 flex-col gap-6 overflow-y-auto p-6">
      {showLiveAccess && canCheck ? <LiveAccess context={context} /> : null}
      {error ? <ErrorNote>{error}</ErrorNote> : null}
      {waiting.length > 0 ? (
        <section
          className="flex min-w-0 flex-col gap-2"
          aria-label={i18nT("Waiting for your approval")}
        >
          <h3 className="text-body font-medium text-foreground">
            {pendingCount > 0
              ? i18nT("Waiting for your approval")
              : i18nT("Just decided")}
          </h3>
          {rows(waiting)}
        </section>
      ) : null}
      {children}
      {changes ? (
        <section
          className="flex min-w-0 flex-col gap-2"
          aria-label={i18nT("Past changes")}
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-body font-medium text-foreground">
              {i18nT("Past changes")}
            </h3>
            <Button size="xs" variant="ghost" onClick={load}>
              {i18nT("Refresh")}
            </Button>
          </div>
          {changes.length === 0 ? (
            <EmptyLine>
              {i18nT("No access changes have been drafted in this project.")}
            </EmptyLine>
          ) : history.length === 0 && rejected.length === 0 ? (
            <EmptyLine>{i18nT("Nothing has been decided before.")}</EmptyLine>
          ) : null}
          {history.length > 0 ? rows(history) : null}
          {rejected.length > 0 ? (
            <>
              <button
                type="button"
                aria-expanded={showRejected}
                onClick={() => setShowRejected((current) => !current)}
                className="self-start text-label text-muted-foreground underline-offset-2 hover:text-foreground hover:underline"
              >
                {showRejected
                  ? i18nT("Hide rejected drafts")
                  : i18nT(
                      "{count, plural, one {Show 1 rejected draft} other {Show {count} rejected drafts}}",
                      { count: rejected.length },
                    )}
              </button>
              {showRejected ? rows(rejected) : null}
            </>
          ) : null}
        </section>
      ) : null}
    </div>
  );
}
