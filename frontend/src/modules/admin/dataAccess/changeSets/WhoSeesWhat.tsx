import { useCallback, useEffect, useMemo, useState } from "react";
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

type ChangeFilter = "active" | "pending" | "all";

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
            onDecided={onDecided}
          />
        </div>
      ) : null}
    </li>
  );
}

/**
 * Drafted access changes with status pills, rejected-retry filtering, inline
 * diff review, live confirmation, and revert. Optionally includes the standing
 * LiveAccess summary above the list when rendered standalone.
 */
export function WhoSeesWhat({
  context,
  canDecide,
  canCheck,
  showLiveAccess = true,
  onPendingCountChange,
}: {
  context: AccessContext;
  canDecide: boolean;
  canCheck: boolean;
  showLiveAccess?: boolean;
  onPendingCountChange?: (count: number) => void;
}) {
  const [changes, setChanges] = useState<AccessChange[] | null>(null);
  const [error, setError] = useState("");
  const [open, setOpen] = useState<string | null>(null);
  const [filter, setFilter] = useState<ChangeFilter>("active");

  const load = useCallback(() => {
    fetchChanges(context)
      .then((data) => {
        setChanges(data.change_sets);
        setError("");
      })
      .catch((cause: unknown) => setError(messageOf(cause)));
  }, [context]);
  useEffect(load, [load]);

  const counts = useMemo(() => {
    const list = changes ?? [];
    const pending = list.filter((item) => item.status === "pending").length;
    const rejected = list.filter((item) => item.status === "rejected").length;
    return {
      pending,
      rejected,
      active: list.length - rejected,
      all: list.length,
    };
  }, [changes]);

  useEffect(() => {
    if (changes !== null) onPendingCountChange?.(counts.pending);
  }, [changes, counts.pending, onPendingCountChange]);

  const visibleChanges = useMemo(() => {
    if (!changes) return [];
    if (filter === "pending")
      return changes.filter((item) => item.status === "pending");
    if (filter === "active")
      return changes.filter((item) => item.status !== "rejected");
    return changes;
  }, [changes, filter]);

  const filterTabs: { id: ChangeFilter; label: string; count: number }[] = [
    {
      id: "active",
      label: i18nT("Pending & applied"),
      count: counts.active,
    },
    {
      id: "pending",
      label: i18nT("Pending"),
      count: counts.pending,
    },
    {
      id: "all",
      label: i18nT("All incl. rejected"),
      count: counts.all,
    },
  ];

  return (
    <div className="flex min-h-0 flex-1 flex-col gap-6 overflow-y-auto p-6">
      {showLiveAccess && canCheck ? <LiveAccess context={context} /> : null}
      <section
        className="flex min-w-0 flex-col gap-3"
        aria-label={i18nT("Access changes")}
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex min-w-0 flex-col gap-0.5">
            <div className="flex flex-wrap items-center gap-2">
              <h3 className="text-body font-medium text-foreground">
                {i18nT("Access changes")}
              </h3>
              <Button size="xs" variant="ghost" onClick={load}>
                {i18nT("Refresh")}
              </Button>
            </div>
            <p className="text-label text-muted-foreground">
              {i18nT(
                "Changes an agent drafted for someone to approve. Open one to see who it affects, confirm it after approval, or revert it.",
              )}
            </p>
          </div>
        </div>
        {error ? <ErrorNote>{error}</ErrorNote> : null}
        {changes && changes.length === 0 ? (
          <EmptyLine>
            {i18nT("No access changes have been drafted in this project.")}
          </EmptyLine>
        ) : null}
        {changes && changes.length > 0 ? (
          <>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div
                role="tablist"
                aria-label={i18nT("Filter access changes")}
                className="inline-flex flex-wrap items-center gap-0.5 rounded-lg border border-border/70 bg-muted/35 p-0.5"
              >
                {filterTabs.map((item) => {
                  const selected = filter === item.id;
                  return (
                    <button
                      key={item.id}
                      type="button"
                      role="tab"
                      aria-selected={selected}
                      onClick={() => setFilter(item.id)}
                      className={cn(
                        "inline-flex items-center gap-1.5 rounded-md border px-2.5 py-1 text-label font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                        selected
                          ? "selection-glass text-foreground"
                          : "border-transparent text-muted-foreground hover:text-foreground",
                      )}
                    >
                      <span>{item.label}</span>
                      <span
                        className={cn(
                          "inline-flex h-4 min-w-4 items-center justify-center rounded-full px-1 text-caption tabular-nums",
                          item.id === "pending" && item.count > 0
                            ? "bg-amber-500/15 text-amber-700 dark:text-amber-400"
                            : "bg-foreground/[0.08] text-muted-foreground",
                        )}
                      >
                        {item.count}
                      </span>
                    </button>
                  );
                })}
              </div>
              {filter === "active" && counts.rejected > 0 ? (
                <button
                  type="button"
                  onClick={() => setFilter("all")}
                  className="text-caption text-muted-foreground underline-offset-2 hover:text-foreground hover:underline"
                >
                  {counts.rejected === 1
                    ? i18nT("1 rejected draft retry hidden")
                    : i18nT("{count} rejected draft retries hidden", {
                        count: counts.rejected,
                      })}
                </button>
              ) : null}
            </div>
            {visibleChanges.length === 0 ? (
              <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-border bg-card px-3.5 py-3">
                <span className="text-label text-muted-foreground">
                  {filter === "pending"
                    ? i18nT("No access changes are waiting for approval.")
                    : i18nT("No pending or applied access changes yet.")}
                </span>
                {counts.rejected > 0 ? (
                  <Button
                    size="xs"
                    variant="outline"
                    onClick={() => setFilter("all")}
                  >
                    {i18nT("Show rejected changes")}
                  </Button>
                ) : null}
              </div>
            ) : (
              <ul className="divide-y divide-border/70 overflow-hidden rounded-lg border border-border bg-card">
                {visibleChanges.map((change) => (
                  <ChangeRow
                    key={change.id}
                    context={context}
                    change={change}
                    open={open === change.id}
                    onToggle={() =>
                      setOpen((current) =>
                        current === change.id ? null : change.id,
                      )
                    }
                    canDecide={canDecide}
                    canCheck={canCheck}
                    onDecided={load}
                  />
                ))}
              </ul>
            )}
          </>
        ) : null}
      </section>
    </div>
  );
}
