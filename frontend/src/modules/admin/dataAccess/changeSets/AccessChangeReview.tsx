import { useCallback, useEffect, useState } from "react";
import { IconKey, IconLock, IconShield } from "@tabler/icons-react";

import { Button } from "@/components/ui/button";
import { Pill } from "@/components/ui/pill";
import { ErrorNote } from "@/components/ui/section";
import { defineSourceText as i18nT } from "@/lib/i18n";
import { ProgressBar } from "../jobDisplay";
import { isInFlight } from "../jobStatus";
import { messageOf, type AccessContext } from "../api";
import {
  decideChange,
  fetchChange,
  revertChange,
  type AccessChange,
  type ChangePreview,
  type ChangeWarning,
  type RuleChange,
} from "./api";
import { ApprovalProgress } from "./ApprovalProgress";
import { ChangePeople } from "./ChangePeople";
import { LiveConfirmation } from "./LiveConfirmation";
import { ruleChangeLabel } from "./sentences";

const POLL_MS = 1500;

function statusOf(status: AccessChange["status"]): {
  label: string;
  tone: "accent" | "good" | "neutral";
} {
  if (status === "pending")
    return { label: i18nT("Waiting for approval"), tone: "accent" };
  if (status === "applied") return { label: i18nT("Applied"), tone: "good" };
  if (status === "rejected")
    return { label: i18nT("Rejected"), tone: "neutral" };
  return { label: i18nT("Reverted"), tone: "neutral" };
}

/** Whether the change still has work the page should wait for. */
function settling(change: AccessChange | null): boolean {
  if (!change) return true;
  return (
    change.finishing ||
    (change.status === "pending" && isInFlight(change.preview?.status)) ||
    (change.applying ?? []).some((job) => isInFlight(job.status))
  );
}

function useChange(context: AccessContext, changeId: string) {
  const [change, setChange] = useState<AccessChange | null>(null);
  const [error, setError] = useState("");
  const [tick, setTick] = useState(0);
  // When the change was read, so the time left is measured from fresh progress.
  const [readAt, setReadAt] = useState(() => Date.now());
  useEffect(() => {
    let live = true;
    fetchChange(context, changeId)
      .then((next) => {
        if (!live) return;
        setChange(next);
        setReadAt(Date.now());
        setError("");
      })
      .catch((cause: unknown) => live && setError(messageOf(cause)));
    return () => {
      live = false;
    };
  }, [context, changeId, tick]);
  useEffect(() => {
    if (change === null || !settling(change)) return;
    // A hidden tab stops polling and catches up as soon as it is shown again.
    const refresh = () => {
      if (!document.hidden) setTick((value) => value + 1);
    };
    const timer = setTimeout(refresh, POLL_MS);
    document.addEventListener("visibilitychange", refresh);
    return () => {
      clearTimeout(timer);
      document.removeEventListener("visibilitychange", refresh);
    };
  }, [change]);
  return { change, setChange, error, readAt };
}

/**
 * One drafted access change: what it does, who it changes in plain English,
 * spot checks, warnings, and the decision. Approve, reject and revert run as
 * the signed-in person, never through the agent that drafted it.
 */
export function AccessChangeReview({
  context,
  changeId,
  canDecide,
  canCheck,
  showStatus = true,
  onDecided,
}: {
  context: AccessContext;
  changeId: string;
  canDecide: boolean;
  canCheck: boolean;
  /** Off where the row around it already shows the status. */
  showStatus?: boolean;
  onDecided?: (change: AccessChange) => void;
}) {
  const { change, setChange, error, readAt } = useChange(context, changeId);
  const [busy, setBusy] = useState(false);
  const [deciding, setDeciding] = useState<"approve" | "reject" | null>(null);
  const [actionError, setActionError] = useState("");
  const [confirmRevert, setConfirmRevert] = useState(false);

  const act = useCallback(
    async (run: () => Promise<AccessChange>) => {
      setBusy(true);
      setActionError("");
      try {
        const next = await run();
        setChange(next);
        onDecided?.(next);
      } catch (cause) {
        setActionError(messageOf(cause));
      } finally {
        setBusy(false);
        setDeciding(null);
        setConfirmRevert(false);
      }
    },
    [onDecided, setChange],
  );

  const decide = (decision: "approve" | "reject") => {
    setDeciding(decision);
    void act(() => decideChange(context, changeId, decision));
  };

  if (!change)
    return error ? (
      <ErrorNote>{error}</ErrorNote>
    ) : (
      <p className="text-xs text-muted-foreground">
        {i18nT("Loading this access change")}
      </p>
    );

  const preview = change.preview;
  const result = preview?.result ?? null;
  const previewFailed = preview?.status === "failed" || Boolean(preview?.error);
  const ready =
    preview?.status === "succeeded" && result !== null && !previewFailed;
  const status = statusOf(change.status);
  const cleanupLeft = change.applied_result?.cleanup_left ?? [];

  return (
    <div
      className="flex min-w-0 flex-col gap-3"
      data-testid="access-change-review"
    >
      <div className="flex min-w-0 flex-wrap items-center gap-2 empty:hidden">
        {showStatus ? <Pill tone={status.tone}>{status.label}</Pill> : null}
        {change.finishing ? (
          <span className="text-xs text-muted-foreground">
            {i18nT("Finishing up. Unused keys are being removed.")}
          </span>
        ) : null}
      </div>
      {change.status === "applied" ? (
        <ApprovalProgress jobs={change.applying ?? []} now={readAt} />
      ) : null}
      {change.summary ? <ChangeSummary summary={change.summary} /> : null}

      {change.status === "pending" && preview && isInFlight(preview.status) ? (
        <div className="flex flex-col gap-1">
          <span className="text-xs text-muted-foreground">
            {i18nT("Working out who will see what after this change.")}
          </span>
          <ProgressBar
            processed={preview.processed}
            total={preview.total}
            status={preview.status}
          />
        </div>
      ) : null}
      {previewFailed ? (
        <ErrorNote>
          {preview?.error ??
            i18nT(
              "The preview of this change failed. Reject it and ask for a new draft.",
            )}
        </ErrorNote>
      ) : null}

      {ready && result.warnings.length > 0 ? (
        <ChangeWarnings
          warnings={result.warnings}
          decided={change.status !== "pending"}
        />
      ) : null}

      {ready ? (
        <ImpactStrip preview={result} decided={change.status !== "pending"} />
      ) : null}

      {ready ? (
        <div className="grid gap-4 md:grid-cols-5">
          <div className="flex min-w-0 flex-col gap-1.5 md:col-span-3">
            <SectionHeading>{i18nT("Who sees what")}</SectionHeading>
            <ChangePeople
              context={context}
              changeId={change.id}
              preview={result}
              canCheck={canCheck}
              canView={canDecide}
            />
          </div>
          {result.rules.length > 0 ? (
            <div className="flex min-w-0 flex-col gap-1.5 md:col-span-2">
              <SectionHeading>{i18nT("What this changes")}</SectionHeading>
              <ul className="m-0 flex list-none flex-col gap-1.5 p-0">
                {result.rules.map((rule) => (
                  <RuleCard key={rule.id} rule={rule} />
                ))}
              </ul>
            </div>
          ) : null}
        </div>
      ) : null}

      {ready &&
      change.status !== "rejected" &&
      (result.inputs ?? []).length > 0 ? (
        <div className="flex flex-col gap-1.5 rounded-md border border-border/70 bg-surface-sunken px-3 py-2">
          <SectionHeading>
            {change.status === "pending"
              ? i18nT("Approving also approves")
              : i18nT("Approving also approved")}
          </SectionHeading>
          <ul
            className="m-0 flex list-none flex-col gap-1 p-0"
            aria-label={i18nT("Inputs")}
          >
            {(result.inputs ?? []).map((input) => (
              <li
                key={input.rule}
                className="break-words text-xs leading-relaxed text-muted-foreground"
              >
                {input.message}
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      {cleanupLeft.length > 0 ? (
        <ul className="flex flex-col gap-0.5 text-xs text-muted-foreground">
          {cleanupLeft.map((item) => (
            <li key={item.id} className="break-words">
              {item.message}
            </li>
          ))}
        </ul>
      ) : null}

      {actionError ? (
        <div role="alert">
          <ErrorNote>{actionError}</ErrorNote>
        </div>
      ) : null}

      {canDecide && change.status === "pending" ? (
        <div
          className="sticky bottom-0 -mx-3.5 flex flex-wrap items-center gap-1.5 border-t border-border/60 bg-card px-3.5 py-2.5"
          data-testid="access-change-decision"
        >
          <Button
            size="sm"
            disabled={busy || !ready}
            onClick={() => decide("approve")}
            className="min-w-24 rounded-md"
          >
            {deciding === "approve" ? i18nT("Approving…") : i18nT("Approve")}
          </Button>
          <Button
            size="sm"
            variant="outline"
            disabled={busy}
            onClick={() => decide("reject")}
            className="min-w-24 rounded-md"
          >
            {deciding === "reject" ? i18nT("Rejecting…") : i18nT("Reject")}
          </Button>
          {!ready && !previewFailed ? (
            <span className="text-label text-muted-foreground">
              {i18nT("You can approve once the preview is ready.")}
            </span>
          ) : null}
        </div>
      ) : null}
      {!canDecide && change.status === "pending" ? (
        <p className="text-xs text-muted-foreground">
          {i18nT("Only someone who can change access rules can approve this.")}
        </p>
      ) : null}

      {change.status === "applied" ? (
        <div className="flex flex-col gap-2">
          {canCheck ? (
            <LiveConfirmation context={context} changeId={change.id} />
          ) : null}
          {canDecide ? (
            confirmRevert ? (
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-xs">
                  {i18nT("Undo every part of this change?")}
                </span>
                <Button
                  size="sm"
                  variant="destructive"
                  disabled={busy || change.finishing}
                  onClick={() =>
                    void act(() => revertChange(context, change.id))
                  }
                  className="rounded-md"
                >
                  {i18nT("Revert this change")}
                </Button>
                <Button
                  size="sm"
                  variant="ghost"
                  disabled={busy}
                  onClick={() => setConfirmRevert(false)}
                  className="rounded-md"
                >
                  {i18nT("Keep it")}
                </Button>
              </div>
            ) : (
              <div>
                <Button
                  size="sm"
                  variant="outline"
                  disabled={busy || change.finishing}
                  onClick={() => setConfirmRevert(true)}
                  className="rounded-md"
                >
                  {i18nT("Revert")}
                </Button>
              </div>
            )
          ) : null}
        </div>
      ) : null}
    </div>
  );
}

function SectionHeading({ children }: { children: React.ReactNode }) {
  return (
    <h4 className="text-caption font-medium text-muted-foreground">
      {children}
    </h4>
  );
}

// A label is one phrase: no sentence ends before its colon.
const LABELLED_LINE = /^([^:.]{3,120}):\s+(.+)$/;

/** The drafter's summary, one paragraph per line, with a leading "Label:" set apart. */
function ChangeSummary({ summary }: { summary: string }) {
  const lines = summary
    .split("\n")
    .map((line) => line.trim())
    .filter(Boolean);
  return (
    <div className="flex flex-col gap-1 text-xs leading-relaxed text-muted-foreground">
      {lines.map((line, index) => {
        const labelled = LABELLED_LINE.exec(line);
        return (
          <p key={index} className="break-words">
            {labelled ? (
              <>
                <span className="font-medium text-foreground">
                  {labelled[1]}:
                </span>{" "}
                {labelled[2]}
              </>
            ) : (
              line
            )}
          </p>
        );
      })}
    </div>
  );
}

/** Before a decision, each warning stands out by how serious it is. After one,
 * they are what the approver was shown, kept quietly for the record. */
function ChangeWarnings({
  warnings,
  decided,
}: {
  warnings: ChangeWarning[];
  decided: boolean;
}) {
  if (decided)
    return (
      <div className="flex flex-col gap-0.5 text-xs text-muted-foreground">
        <span>{i18nT("Shown when this change was reviewed:")}</span>
        <ul className="ml-4 list-disc" aria-label={i18nT("Warnings")}>
          {warnings.map((warning, index) => (
            <li key={`${warning.code}:${index}`} className="break-words">
              {warning.message}
            </li>
          ))}
        </ul>
      </div>
    );
  return (
    <ul className="flex flex-col gap-1.5" aria-label={i18nT("Warnings")}>
      {warnings.map((warning, index) => (
        <li
          key={`${warning.code}:${index}`}
          className={
            warning.severity === "serious"
              ? "break-words rounded border border-destructive/40 bg-destructive/5 px-2 py-1.5 text-sm text-destructive"
              : "break-words rounded border border-amber-500/40 bg-amber-500/5 px-2 py-1.5 text-sm text-amber-700 dark:text-amber-400"
          }
        >
          {warning.message}
        </li>
      ))}
    </ul>
  );
}

/** The change at a glance: who it reaches and how many records move. */
function ImpactStrip({
  preview,
  decided,
}: {
  preview: ChangePreview;
  /** After a decision the counts are a record of what was shown, so they stay quiet. */
  decided: boolean;
}) {
  const changed = preview.people.filter((person) => person.changed).length;
  let lost = 0;
  let gained = 0;
  for (const person of preview.people)
    for (const counts of Object.values(person.groups)) {
      lost += counts.lost.length;
      gained += counts.gained.length;
    }
  const tiles = [
    {
      key: "people",
      value: i18nT("{changed} of {total}", {
        changed,
        total: preview.people.length,
      }),
      caption: i18nT("people see something different"),
      tone: "text-foreground",
    },
    {
      key: "lost",
      value: String(lost),
      caption: i18nT("record views removed"),
      tone: lost > 0 && !decided ? "text-destructive" : "text-foreground",
    },
    {
      key: "gained",
      value: String(gained),
      caption: i18nT("record views added"),
      tone: gained > 0 && !decided ? "text-primary" : "text-foreground",
    },
    {
      key: "rules",
      value: String(preview.rules.length),
      caption: i18nT(
        "{count, plural, one {rule changes} other {rules change}}",
        { count: preview.rules.length },
      ),
      tone: "text-foreground",
    },
  ];
  return (
    <dl
      className="m-0 grid grid-cols-2 overflow-hidden rounded-lg border border-border/60 md:grid-cols-4"
      aria-label={i18nT("Impact")}
    >
      {tiles.map((tile) => (
        <div
          key={tile.key}
          className="flex min-w-0 flex-col gap-0.5 border-border/60 bg-surface-sunken px-3 py-2.5 [&:not(:last-child)]:border-r"
        >
          <dd
            className={`m-0 text-xl font-semibold tabular-nums leading-tight ${tile.tone}`}
          >
            {tile.value}
          </dd>
          <dt className="text-caption text-muted-foreground">{tile.caption}</dt>
        </div>
      ))}
    </dl>
  );
}

/** One rule the change adds, edits or removes, with what it reaches. */
function RuleCard({ rule }: { rule: RuleChange }) {
  const restricts = rule.records_matched !== undefined;
  const grants = rule.people_given_access !== undefined;
  const Icon = restricts ? IconLock : grants ? IconKey : IconShield;
  return (
    <li className="flex min-w-0 gap-2.5 rounded-lg border border-border/60 bg-surface-sunken px-3 py-2.5">
      <span
        aria-hidden
        className="mt-0.5 inline-flex size-7 shrink-0 items-center justify-center rounded-md bg-surface-active text-primary"
      >
        <Icon size={15} />
      </span>
      <div className="flex min-w-0 flex-1 flex-col gap-1">
        <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1">
          <span className="break-words text-xs font-semibold text-foreground">
            {rule.name}
          </span>
          <Pill tone={rule.change === "deleted" ? "danger" : "accent"}>
            {ruleChangeLabel(rule.change)}
          </Pill>
        </div>
        {rule.outline ? (
          <>
            <span className="break-words text-xs text-muted-foreground">
              {rule.outline.heading}
            </span>
            <ul className="ml-4 list-disc text-xs text-foreground">
              {rule.outline.items.map((item) => (
                <li key={item} className="break-words">
                  {item}
                </li>
              ))}
            </ul>
          </>
        ) : (
          <span className="break-words text-xs leading-relaxed text-muted-foreground">
            {rule.description}
          </span>
        )}
      </div>
      {restricts || grants ? (
        <div className="flex shrink-0 flex-col items-end">
          <span className="text-sm font-semibold tabular-nums text-foreground">
            {restricts ? rule.records_matched : rule.people_given_access}
          </span>
          <span className="text-caption text-muted-foreground">
            {restricts
              ? i18nT("{count, plural, one {record} other {records}}", {
                  count: rule.records_matched ?? 0,
                })
              : i18nT("{count, plural, one {person} other {people}}", {
                  count: rule.people_given_access ?? 0,
                })}
          </span>
        </div>
      ) : null}
    </li>
  );
}
