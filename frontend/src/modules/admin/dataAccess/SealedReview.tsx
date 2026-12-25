import { useEffect, useState } from "react";
import { defineSourceText as i18nT } from "@/lib/i18n";
import { Button } from "@/components/ui/button";
import { useAuth } from "@/providers/AuthProvider";
import {
  accessRequest,
  messageOf,
  type AccessContext,
  type AccessKey,
} from "./api";
import { running, useAccessJob } from "./jobState";
import {
  CollapsibleSection,
  EmptyLine,
  ProgressBar,
  StatusPill,
} from "./jobDisplay";
import { operationName, type Operation } from "./markings/api";
import { fieldClass } from "@/components/ui/field";
import { Pill } from "@/components/ui/pill";
import { ErrorNote } from "@/components/ui/section";

interface Approval {
  approval_id: string;
  actor_id: string;
  display_name: string;
  approved_at: string;
  current: boolean;
}
interface SealedRequirement {
  id: string;
  target_name?: string | null;
  property_name: string | null;
  operation: string;
  key_id: string;
  version: number;
  evidence_digest: string;
  approvals: Approval[];
  work_id: string | null;
  control_only?: boolean;
}
interface ApprovalResult {
  status: "pending" | "queued";
  work_id?: string;
}

export function SealedReview({
  context,
  editable,
  keys,
  base = "/sealed-requirements",
  jobBase = "/jobs",
}: {
  context: AccessContext;
  editable: boolean;
  keys: AccessKey[];
  base?: string;
  jobBase?: string;
}) {
  const { user } = useAuth();
  const [open, setOpen] = useState(false);
  const [items, setItems] = useState<SealedRequirement[]>([]);
  const [cursor, setCursor] = useState<string | null>(null);
  const [next, setNext] = useState<string | null>(null);
  const [previous, setPrevious] = useState<(string | null)[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [reason, setReason] = useState("");
  const [refresh, setRefresh] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [loaded, setLoaded] = useState(false);
  const [jobId, setJobId] = useState<string | null>(null);
  const { job, error: jobError } = useAccessJob(
    context,
    jobId,
    refresh,
    jobBase,
  );
  const finished = job && !running(job) ? `${job.id}:${job.status}` : null;
  useEffect(() => {
    if (!open) return;
    let live = true;
    const query = new URLSearchParams({ limit: "100" });
    if (cursor) query.set("cursor", cursor);
    void accessRequest<{
      items: SealedRequirement[];
      next_cursor: string | null;
    }>(context, `${base}?${query}`)
      .then((data) => {
        if (!live) return;
        setItems(data.items);
        setNext(data.next_cursor);
        setLoaded(true);
        setError("");
      })
      .catch((e) => {
        if (live) setError(messageOf(e));
      });
    return () => {
      live = false;
    };
  }, [context, base, open, cursor, refresh, finished]);
  const approve = async (item: SealedRequirement) => {
    setBusy(true);
    setError("");
    try {
      const result = await accessRequest<ApprovalResult>(
        context,
        `${base}/${item.id}/approvals`,
        "POST",
        {
          expected_version: item.version,
          expected_digest: item.evidence_digest,
          reason: reason.trim(),
        },
      );
      if (result.work_id) setJobId(result.work_id);
      setSelected(null);
      setReason("");
      setRefresh((value) => value + 1);
    } catch (e) {
      setError(messageOf(e));
    } finally {
      setBusy(false);
    }
  };
  const withdraw = async (item: SealedRequirement, approval: Approval) => {
    setBusy(true);
    setError("");
    try {
      await accessRequest(
        context,
        `${base}/${item.id}/approvals/${approval.approval_id}`,
        "DELETE",
      );
      setRefresh((value) => value + 1);
    } catch (e) {
      setError(messageOf(e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <CollapsibleSection
      className="shrink-0"
      onToggle={setOpen}
      title={i18nT("Sealed clearance removal")}
      description={i18nT(
        "Two authorized people must independently approve the same change. Existing rules may still restrict access.",
      )}
      actions={loaded ? <Pill tone="warn">{items.length}</Pill> : undefined}
    >
      {(error || jobError) && (
        <div className="p-3">
          <ErrorNote>{error || jobError}</ErrorNote>
        </div>
      )}
      <div className="max-h-96 overflow-y-auto">
        {!items.length && (
          <EmptyLine>{i18nT("No sealed requirements to review.")}</EmptyLine>
        )}
        <ul className="divide-y">
          {items.map((item) => {
            const own = item.approvals.find(
              (approval) => approval.actor_id === user?.user_id,
            );
            const current = item.approvals.filter(
              (approval) => approval.current,
            ).length;
            return (
              <li key={item.id} className="grid gap-2 px-4 py-3">
                <div className="flex min-w-0 flex-wrap items-center gap-2">
                  <span className="min-w-0 flex-1 truncate text-meta font-medium">
                    {item.target_name || i18nT("Restricted record")}
                    {item.property_name ? ` · ${item.property_name}` : ""}
                  </span>
                  <Pill>
                    {keys.find((key) => key.id === item.key_id)?.name ||
                      i18nT("Required clearance")}
                  </Pill>
                  <Pill tone="accent">
                    {item.control_only
                      ? i18nT("Removal approval")
                      : (operationName(item.operation as Operation) ??
                        item.operation)}
                  </Pill>
                  <Pill tone={current >= 2 ? "good" : "warn"}>
                    {i18nT("{count} of 2 approvals", { count: current })}
                  </Pill>
                </div>
                {!!item.approvals.length && (
                  <p className="text-xs text-muted-foreground">
                    {i18nT("Approved by")}{" "}
                    {item.approvals
                      .map((approval) =>
                        approval.current
                          ? approval.display_name
                          : i18nT("{name} · authority withdrawn", {
                              name: approval.display_name,
                            }),
                      )
                      .join(", ")}
                  </p>
                )}
                <div className="flex flex-wrap items-center gap-1.5">
                  {editable && !own && (
                    <Button
                      size="sm"
                      variant="outline"
                      disabled={busy || running(job)}
                      onClick={() => {
                        setSelected(item.id);
                        setReason("");
                      }}
                    >
                      {i18nT("Review removal")}
                    </Button>
                  )}
                  {editable && own && (
                    <Button
                      size="sm"
                      variant="ghost"
                      disabled={busy}
                      onClick={() => void withdraw(item, own)}
                    >
                      {i18nT("Withdraw my approval")}
                    </Button>
                  )}
                  {item.work_id && (
                    <Button
                      size="sm"
                      variant="ghost"
                      onClick={() => setJobId(item.work_id)}
                    >
                      {i18nT("View progress")}
                    </Button>
                  )}
                </div>
                {selected === item.id && editable && (
                  <div className="flex min-w-0 flex-wrap items-center gap-2 rounded-lg bg-muted/40 p-2.5">
                    <input
                      className={`${fieldClass} min-w-0 flex-1`}
                      aria-label={i18nT("Reason for removing clearance")}
                      placeholder={i18nT("Reason for removing clearance")}
                      maxLength={4000}
                      value={reason}
                      onChange={(event) => setReason(event.target.value)}
                    />
                    <Button
                      size="sm"
                      disabled={busy || !reason.trim()}
                      onClick={() => void approve(item)}
                    >
                      {i18nT("Approve removal")}
                    </Button>
                    <Button
                      size="sm"
                      variant="ghost"
                      onClick={() => setSelected(null)}
                    >
                      {i18nT("Cancel")}
                    </Button>
                  </div>
                )}
              </li>
            );
          })}
        </ul>
        {job && (
          <div className="grid gap-1.5 border-t bg-surface-sunken px-4 py-3">
            <div className="flex flex-wrap items-center gap-2">
              <StatusPill status={job.status} />
              <span className="text-xs text-muted-foreground tabular-nums">
                {job.processed} {i18nT("processed")}
              </span>
              <span className="flex-1" />
              {editable && running(job) && (
                <Button
                  size="sm"
                  variant="ghost"
                  onClick={async () => {
                    try {
                      await accessRequest(
                        context,
                        `${jobBase}/${job.id}/cancel`,
                        "POST",
                      );
                      setRefresh((value) => value + 1);
                    } catch (e) {
                      setError(messageOf(e));
                    }
                  }}
                >
                  {i18nT("Cancel")}
                </Button>
              )}
              {editable && ["failed", "cancelled"].includes(job.status) && (
                <Button
                  size="sm"
                  variant="outline"
                  onClick={async () => {
                    try {
                      await accessRequest(
                        context,
                        `${jobBase}/${job.id}/retry`,
                        "POST",
                      );
                      setRefresh((value) => value + 1);
                    } catch (e) {
                      setError(messageOf(e));
                    }
                  }}
                >
                  {i18nT("Retry")}
                </Button>
              )}
            </div>
            <ProgressBar
              processed={job.processed}
              total={job.total}
              status={job.status}
            />
            {job.error && (
              <p role="alert" className="text-xs text-destructive">
                {job.error}
              </p>
            )}
          </div>
        )}
      </div>
      {(!!previous.length || !!next) && (
        <div className="flex justify-end gap-1.5 border-t px-4 py-2">
          <Button
            size="sm"
            variant="ghost"
            disabled={!previous.length}
            onClick={() => {
              setCursor(previous[previous.length - 1]);
              setPrevious((values) => values.slice(0, -1));
              setSelected(null);
            }}
          >
            {i18nT("Previous")}
          </Button>
          <Button
            size="sm"
            variant="ghost"
            disabled={!next}
            onClick={() => {
              setPrevious((values) => [...values, cursor]);
              setCursor(next);
              setSelected(null);
            }}
          >
            {i18nT("Next")}
          </Button>
        </div>
      )}
    </CollapsibleSection>
  );
}
