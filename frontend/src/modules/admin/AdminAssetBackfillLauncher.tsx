import {
  IconLoader2,
  IconPlayerPlay,
  IconPlayerStop,
  IconRefresh,
} from "@tabler/icons-react";
import { useRef, useState } from "react";
import { apiFetch } from "@/api/client";
import { defineSourceText, useI18n } from "@/lib/i18n";

interface PartitionShape {
  kind: "dynamic" | "static" | "none";
  name: string | null;
}

interface BackfillAsset {
  key: string;
  partitions: PartitionShape;
}

interface BackfillPlannedPartition {
  key: string;
  partition_key: string;
}

interface BackfillRunResultRow {
  key: string;
  partition_key: string;
  status: "success" | "failed" | "skipped_upstream_failed" | string;
  duration_ms: number;
  error: string | null;
}

interface BackfillResponse {
  asset_key: string;
  dry_run: boolean;
  cascade: boolean;
  tenant_id: string | null;
  project_id: string | null;
  partition_kind: "dynamic" | "time" | string;
  planned: BackfillPlannedPartition[];
  total: number;
  succeeded: number;
  failed: number;
  per_partition: BackfillRunResultRow[];
}

interface BackfillRequestBody {
  dry_run: boolean;
  cascade: boolean;
  since?: string;
  until?: string;
  project_id?: string;
  partition_keys?: string[];
  limit?: number;
}

type BackfillStatus = "idle" | "planning" | "running" | "cancelled";

export function AdminAssetBackfillLauncher({
  asset,
  onBackfillExecuted,
}: {
  asset: BackfillAsset;
  onBackfillExecuted: () => Promise<void>;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const [cascade, setCascade] = useState(false);
  const [limit, setLimit] = useState("100");
  const [projectId, setProjectId] = useState("");
  const [partitionKeys, setPartitionKeys] = useState("");
  const [since, setSince] = useState("");
  const [until, setUntil] = useState("");
  const [formError, setFormError] = useState<string | null>(null);
  const [result, setResult] = useState<BackfillResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [status, setStatus] = useState<BackfillStatus>("idle");
  const abortRef = useRef<AbortController | null>(null);

  const inFlight = status === "planning" || status === "running";
  const isDynamic = asset.partitions.kind === "dynamic";
  const isRunnable = asset.partitions.kind !== "none";

  function buildBody(dryRun: boolean): BackfillRequestBody | null {
    const body: BackfillRequestBody = { dry_run: dryRun, cascade };
    if (isDynamic) {
      const parsedLimit = Number(limit);
      if (
        !Number.isInteger(parsedLimit) ||
        parsedLimit < 1 ||
        parsedLimit > 500
      ) {
        setFormError(defineSourceText("Limit must be a whole number from 1 to 500."));
        return null;
      }
      body.limit = parsedLimit;
      const trimmedProject = projectId.trim();
      if (trimmedProject) body.project_id = trimmedProject;
      const keys = partitionKeys
        .split(/[\n,]/)
        .map((key) => key.trim())
        .filter(Boolean);
      if (keys.length > 0) body.partition_keys = keys;
    } else {
      if (!since || !until) {
        setFormError(
          defineSourceText("Since and until are required for time-partitioned assets."),
        );
        return null;
      }
      body.since = new Date(since).toISOString();
      body.until = new Date(until).toISOString();
    }
    setFormError(null);
    return body;
  }

  async function submit(dryRun: boolean) {
    const body = buildBody(dryRun);
    if (!body) return;

    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;
    setStatus(body.dry_run ? "planning" : "running");
    setError(null);
    try {
      const response = await apiFetch<BackfillResponse>(
        `/admin/assets/${encodeURIComponent(asset.key)}/backfill`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
          signal: controller.signal,
        },
      );
      setResult(response);
      setStatus("idle");
      if (!response.dry_run) {
        try {
          await onBackfillExecuted();
        } catch {
          // Preserve the completed backfill summary if the secondary refresh fails.
        }
      }
    } catch (err) {
      if (controller.signal.aborted) {
        setStatus("cancelled");
        setError(defineSourceText("Backfill request cancelled."));
      } else {
        setStatus("idle");
        setError(
          err instanceof Error ? err.message : defineSourceText("Backfill request failed"),
        );
      }
    } finally {
      if (abortRef.current === controller) {
        abortRef.current = null;
      }
    }
  }

  function cancel() {
    abortRef.current?.abort();
  }

  return (
    <div
      className="border-border bg-background rounded border px-2 py-2"
      data-testid={`asset-backfill-${asset.key}`}
    >
      <div className="mb-2 flex items-center justify-between gap-2">
        <div>
          <div className="text-muted-foreground text-caption font-medium uppercase tracking-wide">
            {i18nT("Rebuild scope")}
          </div>
          <div className="text-muted-foreground text-caption">
            {i18nT("Choose which historical work items to recompute.")}
          </div>
        </div>
        {inFlight && (
          <button
            type="button"
            onClick={cancel}
            className="border-border hover:bg-surface-hover flex items-center gap-1 rounded border px-1.5 py-0.5 text-caption"
            data-testid={`asset-backfill-cancel-${asset.key}`}
          >
            <IconPlayerStop size={10} />
            {i18nRich("Cancel request")}
          </button>
        )}
      </div>

      {!isRunnable ? (
        <p className="text-muted-foreground text-caption italic">
          {i18nT(
            "This job runs as one whole-system task, so it does not support scoped historical rebuilds.",
          )}
        </p>
      ) : (
        <div className="space-y-2">
          <div className="grid gap-2 sm:grid-cols-2">
            <label className="flex items-center gap-2 text-caption">
              <input
                type="checkbox"
                checked={cascade}
                onChange={(event) => setCascade(event.target.checked)}
                className="h-3.5 w-3.5"
              />
              <span>{i18nT("Also rebuild dependent jobs")}</span>
            </label>
            {isDynamic && (
              <label className="flex flex-col gap-1 text-caption">
                <span className="text-muted-foreground">
                  {i18nT("Work item limit")}
                </span>
                <input
                  type="number"
                  min={1}
                  max={500}
                  step={1}
                  value={limit}
                  onChange={(event) => setLimit(event.target.value)}
                  className="border-border bg-background rounded border px-2 py-1 text-caption"
                  data-testid={`asset-backfill-limit-${asset.key}`}
                />
              </label>
            )}
          </div>

          {isDynamic ? (
            <div className="grid gap-2 sm:grid-cols-2">
              <label className="flex flex-col gap-1 text-caption">
                <span className="text-muted-foreground">
                  {i18nT("Limit to project")}
                </span>
                <input
                  value={projectId}
                  onChange={(event) => setProjectId(event.target.value)}
                  placeholder={i18nT("optional project ID")}
                  className="border-border bg-background rounded border px-2 py-1 font-mono text-caption"
                  data-testid={`asset-backfill-project-${asset.key}`}
                />
              </label>
              <label className="flex flex-col gap-1 text-caption">
                <span className="text-muted-foreground">
                  {i18nT("Specific work items")}
                </span>
                <textarea
                  value={partitionKeys}
                  onChange={(event) => setPartitionKeys(event.target.value)}
                  placeholder={i18nT(
                    "optional IDs, comma or newline separated",
                  )}
                  rows={2}
                  className="border-border bg-background rounded border px-2 py-1 font-mono text-caption"
                  data-testid={`asset-backfill-keys-${asset.key}`}
                />
              </label>
            </div>
          ) : (
            <div className="grid gap-2 sm:grid-cols-2">
              <label className="flex flex-col gap-1 text-caption">
                <span className="text-muted-foreground">{i18nT("Since")}</span>
                <input
                  type="datetime-local"
                  value={since}
                  onChange={(event) => setSince(event.target.value)}
                  className="border-border bg-background rounded border px-2 py-1 text-caption"
                  data-testid={`asset-backfill-since-${asset.key}`}
                />
              </label>
              <label className="flex flex-col gap-1 text-caption">
                <span className="text-muted-foreground">{i18nT("Until")}</span>
                <input
                  type="datetime-local"
                  value={until}
                  onChange={(event) => setUntil(event.target.value)}
                  className="border-border bg-background rounded border px-2 py-1 text-caption"
                  data-testid={`asset-backfill-until-${asset.key}`}
                />
              </label>
            </div>
          )}

          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={() => submit(true)}
              disabled={inFlight}
              className="border-border hover:bg-surface-hover flex items-center gap-1 rounded border px-1.5 py-0.5 text-caption disabled:opacity-50"
              data-testid={`asset-backfill-plan-${asset.key}`}
            >
              {status === "planning" ? (
                <IconLoader2 size={10} className="animate-spin" />
              ) : (
                <IconRefresh size={10} />
              )}{" "}
              {i18nRich("Preview")}
            </button>
            <button
              type="button"
              onClick={() => submit(false)}
              disabled={inFlight}
              className="border-border hover:bg-surface-hover flex items-center gap-1 rounded border px-1.5 py-0.5 text-caption disabled:opacity-50"
              data-testid={`asset-backfill-run-${asset.key}`}
            >
              {status === "running" ? (
                <IconLoader2 size={10} className="animate-spin" />
              ) : (
                <IconPlayerPlay size={10} />
              )}{" "}
              {i18nRich("Rebuild")}
            </button>
            {inFlight && (
              <span className="text-muted-foreground text-caption">
                {status === "planning"
                  ? i18nT("Planning...")
                  : i18nT("Rebuilding...")}
              </span>
            )}
            {status === "cancelled" && (
              <span className="text-amber-400 text-caption">
                {i18nT("Cancelled")}
              </span>
            )}
          </div>

          {(formError || error) && (
            <div className="border-destructive/30 bg-destructive/10 text-destructive rounded border px-2 py-1 text-caption">
              {formError || error}
            </div>
          )}

          {result && <BackfillSummary result={result} />}
        </div>
      )}
    </div>
  );
}

function BackfillSummary({ result }: { result: BackfillResponse }) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const failedRows = result.per_partition.filter(
    (row) => row.status === "failed",
  );
  const shownRows = result.per_partition.slice(0, 8);
  return (
    <div
      className="border-border bg-muted/30 rounded border px-2 py-2 text-caption"
      data-testid={`asset-backfill-summary-${result.asset_key}`}
    >
      <div className="mb-1 flex flex-wrap items-center gap-2">
        <span className="font-medium">
          {result.dry_run ? i18nT("Rebuild preview") : i18nT("Rebuild result")}
        </span>
        <span className="text-muted-foreground">
          {i18nT("{count, plural, one {# work item} other {# work items}}", {
            count: result.total,
          })}
        </span>
        <span className="text-emerald-400">
          {i18nRich("{value0} succeeded", { value0: result.succeeded })}
        </span>
        <span
          className={
            result.failed > 0 ? "text-rose-400" : "text-muted-foreground"
          }
        >
          {i18nRich("{value0} failed", { value0: result.failed })}
        </span>
      </div>
      {result.planned.length > 0 && (
        <div className="text-muted-foreground">
          {i18nT(
            "{count, plural, one {Planned # compute run{suffix}.} other {Planned # compute runs{suffix}.}}",
            {
              count: result.planned.length,
              suffix: result.cascade ? i18nT(", including dependent jobs") : "",
            },
          )}
        </div>
      )}
      {shownRows.length > 0 && (
        <div className="mt-2 space-y-1">
          {shownRows.map((row) => (
            <div
              key={`${row.key}:${row.partition_key}`}
              className="border-border bg-background flex items-center gap-2 rounded border px-2 py-1"
            >
              {i18nRich(
                "<tag0> {value0} · {value1} </tag0> <tag1> {value2} </tag1> <tag2> {value3} ms</tag2>",
                {
                  value0: humanizeBackfillIdentifier(row.key),
                  value1: formatWorkItem(row.partition_key),
                  tag0: (chunks) => (
                    <span className="min-w-0 flex-1 truncate">{chunks}</span>
                  ),
                  value2: formatBackfillStatus(row.status),
                  tag1: (chunks) => (
                    <span
                      className={
                        row.status === "failed"
                          ? "text-rose-400"
                          : "text-emerald-400"
                      }
                    >
                      {chunks}
                    </span>
                  ),
                  value3: row.duration_ms,
                  tag2: (chunks) => (
                    <span className="text-muted-foreground">{chunks}</span>
                  ),
                },
              )}
            </div>
          ))}
          {result.per_partition.length > shownRows.length && (
            <div className="text-muted-foreground text-caption">
              {i18nRich("Showing {value0} of {value1} run results.", {
                value0: shownRows.length,
                value1: result.per_partition.length,
              })}
            </div>
          )}
        </div>
      )}
      {failedRows.length > 0 && (
        <div className="border-destructive/30 bg-destructive/10 text-destructive mt-2 rounded border px-2 py-1 text-caption">
          {failedRows[0].error || i18nT("One or more partitions failed.")}
        </div>
      )}
    </div>
  );
}

function humanizeBackfillIdentifier(value: string) {
  return value
    .replace(/[_-]+/g, " ")
    .replace(/\b\w/g, (letter) => letter.toUpperCase());
}

function formatWorkItem(value: string) {
  if (
    /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(
      value,
    )
  ) {
    return `item ${value.slice(0, 8)}`;
  }
  return value;
}

function formatBackfillStatus(status: string) {
  if (status === "success") return "ok";
  if (status === "skipped_upstream_failed") return "skipped";
  return status.replace(/_/g, " ");
}
