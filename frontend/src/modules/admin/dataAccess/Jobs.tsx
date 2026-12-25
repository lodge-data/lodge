import { defineSourceText as i18nT } from "@/lib/i18n";
import { useEffect, useState } from "react";
import { running } from "./jobState";
import { Button } from "@/components/ui/button";
import {
  CollapsibleSection,
  EmptyLine,
  PagerRow,
  ProgressBar,
  StatusPill,
} from "./jobDisplay";
import { formatWhen } from "./jobStatus";
import {
  accessRequest,
  messageOf,
  type AccessContext,
  type Job,
  type Options,
} from "./api";
import { Pill } from "@/components/ui/pill";
import { ErrorNote } from "@/components/ui/section";

interface PreviewGroup {
  records: number;
  people: number;
  markings: string[];
  scopes: { dimension: string; keys: string[] }[];
  samples: { id: string; name: string | null }[];
}
interface GrantChange {
  principal_kind: string;
  principal_id: string;
  keys: string[];
  dimensions: string[];
}
export function AccessJobResult({
  job,
  options,
}: {
  job: Job;
  options: Options;
}) {
  const result = job.result;
  if (!result) return null;
  const rawRows = result.target === "table_rows";
  const facts = [
    [
      rawRows ? i18nT("Table rows checked") : i18nT("Records scanned"),
      result.scanned,
    ],
    [
      rawRows ? i18nT("Table rows matched") : i18nT("Records matched"),
      result.matching,
    ],
    [i18nT("Added"), result.added],
    [i18nT("Removed"), result.removed],
    [i18nT("Changed"), result.changed],
    [i18nT("New key values"), result.unseen_values],
    [i18nT("People receiving access"), result.holding],
    [i18nT("People gaining access"), result.gaining_total],
    [i18nT("People losing access"), result.losing_total],
  ].filter(([, value]) => typeof value === "number");
  return (
    <div className="grid gap-3 text-meta">
      <dl className="grid grid-cols-1 gap-x-6 gap-y-1.5 sm:grid-cols-2">
        {facts.map(([label, value]) => (
          <div
            key={String(label)}
            className="flex items-baseline justify-between gap-2 border-b py-1"
          >
            <dt className="text-muted-foreground">{String(label)}</dt>
            <dd className="font-medium tabular-nums">{String(value)}</dd>
          </div>
        ))}
      </dl>
      {!rawRows && Array.isArray(result.groups) && (
        <div className="max-h-80 overflow-y-auto rounded-lg border">
          {(result.groups as PreviewGroup[]).map((group, index) => (
            <div key={index} className="border-b px-3 py-2 last:border-b-0">
              <div>
                {group.records} {i18nT("records ·")}
                {group.people} {i18nT("people can read")}
              </div>
              <div className="text-muted-foreground">
                {[
                  ...group.scopes.map(
                    (scope) =>
                      `${scope.dimension}: ${scope.keys.join(" or ") || i18nT("No matching keys")}`,
                  ),
                  ...group.markings,
                ].join(" · ")}
              </div>
              <div className="mt-1 text-muted-foreground">
                {i18nT("Examples:")}
                {group.samples
                  .map((sample) => sample.name || i18nT("Unnamed record"))
                  .join(", ")}
              </div>
            </div>
          ))}
        </div>
      )}
      {(["gaining", "losing"] as const).map(
        (direction) =>
          Array.isArray(result[direction]) &&
          (result[direction] as GrantChange[]).length > 0 && (
            <div
              key={direction}
              className="max-h-64 overflow-y-auto rounded-lg border"
            >
              <div className="sticky top-0 bg-muted/60 px-3 py-1.5 text-xs font-medium backdrop-blur">
                {direction === "gaining"
                  ? i18nT("Gaining access")
                  : i18nT("Losing access")}
              </div>
              {(result[direction] as GrantChange[]).map((change, index) => (
                <div key={index} className="border-t px-3 py-2">
                  <div>
                    {options.users.find(
                      (user) => user.id === change.principal_id,
                    )?.name ??
                      i18nT("{kind} account", { kind: change.principal_kind })}
                  </div>
                  <div className="text-muted-foreground">
                    {[
                      ...change.keys,
                      ...change.dimensions.map((name) => `All ${name}`),
                    ].join(", ")}
                  </div>
                </div>
              ))}
            </div>
          ),
      )}
    </div>
  );
}

type Row = Job & { created_at?: string; finished_at?: string | null };

const kindName = (job: Job) =>
  job.rule_name ||
  ({
    record: i18nT("Record classification"),
    principal: i18nT("Access refresh"),
    rule_preview: i18nT("Rule preview"),
    check_access: i18nT("Access check"),
    input_approve: i18nT("Access input review"),
    storage_cleanup: i18nT("Storage cleanup"),
    sharing_apply: i18nT("Sharing updates"),
  }[job.kind] ??
    i18nT("Rule application"));

const cancellable = [
  "rule_apply",
  "rule_remove",
  "rule_preview",
  "check_access",
  "input_approve",
  "storage_cleanup",
  "sharing_apply",
];

export function AccessWork({
  context,
  editable,
  base = "/jobs",
}: {
  context: AccessContext;
  editable: boolean;
  base?: string;
}) {
  const [jobs, setJobs] = useState<Row[]>([]);
  const [open, setOpen] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState("");
  const [offset, setOffset] = useState(0);
  const [total, setTotal] = useState(0);
  const [refresh, setRefresh] = useState(0);
  useEffect(() => {
    if (!open) return;
    let live = true;
    let timer: ReturnType<typeof setTimeout>;
    const load = async () => {
      try {
        const data = await accessRequest<{ jobs: Row[]; total: number }>(
          context,
          `${base}?limit=25&offset=${offset}`,
        );
        if (!live) return;
        setJobs(data.jobs);
        setTotal(data.total);
        setLoaded(true);
        setError("");
        if (data.jobs.some(running))
          timer = setTimeout(() => void load(), 1500);
      } catch (e) {
        if (live) setError(messageOf(e));
      }
    };
    void load();
    return () => {
      live = false;
      clearTimeout(timer);
    };
  }, [context, base, offset, refresh, open]);
  const act = async (job: Job, action: "cancel" | "retry") => {
    try {
      await accessRequest(context, `${base}/${job.id}/${action}`, "POST");
      setRefresh((value) => value + 1);
    } catch (e) {
      setError(messageOf(e));
    }
  };
  return (
    <CollapsibleSection
      className="shrink-0"
      onToggle={setOpen}
      title={i18nT("Processing history")}
      description={i18nT(
        "Background work started by access changes, with live progress.",
      )}
      actions={loaded ? <Pill>{total}</Pill> : undefined}
    >
      {error && (
        <div className="p-3">
          <ErrorNote>{error}</ErrorNote>
        </div>
      )}
      <div className="max-h-96 overflow-y-auto">
        {loaded && !jobs.length && (
          <EmptyLine>{i18nT("No background work has run yet.")}</EmptyLine>
        )}
        <ul className="divide-y">
          {jobs.map((job) => (
            <li key={job.id} className="grid gap-1.5 px-4 py-3">
              <div className="flex flex-wrap items-center gap-2">
                <span className="min-w-0 flex-1 truncate text-meta font-medium">
                  {kindName(job)}
                </span>
                <StatusPill status={job.status} />
                {editable &&
                  ["queued", "running"].includes(job.status) &&
                  cancellable.includes(job.kind) && (
                    <Button
                      size="sm"
                      variant="ghost"
                      onClick={() => void act(job, "cancel")}
                    >
                      {i18nT("Cancel")}
                    </Button>
                  )}
                {editable && ["failed", "cancelled"].includes(job.status) && (
                  <Button
                    size="sm"
                    variant="outline"
                    onClick={() => void act(job, "retry")}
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
              <p className="flex flex-wrap gap-x-3 text-caption text-muted-foreground tabular-nums">
                <span>
                  {i18nT("{count} processed", { count: job.processed })}
                </span>
                {job.created_at && (
                  <span>
                    {i18nT("Started {when}", {
                      when: formatWhen(job.created_at),
                    })}
                  </span>
                )}
                {job.finished_at && (
                  <span>
                    {i18nT("Finished {when}", {
                      when: formatWhen(job.finished_at),
                    })}
                  </span>
                )}
              </p>
              {job.error && (
                <p className="break-words text-xs text-destructive">
                  {job.error}
                </p>
              )}
            </li>
          ))}
        </ul>
      </div>
      <PagerRow
        offset={offset}
        total={total}
        size={25}
        onChange={setOffset}
        previousLabel={i18nT("Previous")}
        nextLabel={i18nT("Next")}
      />
    </CollapsibleSection>
  );
}
