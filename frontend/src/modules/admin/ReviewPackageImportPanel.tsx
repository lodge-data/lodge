import {
  IconAlertTriangle,
  IconCheck,
  IconLoader2,
  IconUpload,
} from "@tabler/icons-react";
import { useMemo, useState } from "react";
import { toast } from "sonner";
import { apiFetch } from "@/api/client";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import type {
  ReviewPackageActionPlanResult,
  ReviewPackageActionImportResult,
  ReviewPackageActionRow,
} from "./entityResolutionTypes";
import { defineSourceText, useI18n, getActiveLocale } from "@/lib/i18n";

const MAX_ACTION_ROWS = 1000;

export function ReviewPackageImportPanel({
  projectId,
  onImported,
  confirmApply,
}: {
  projectId: string;
  onImported: () => Promise<void>;
  confirmApply: (summary: string) => Promise<boolean>;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const [batchId, setBatchId] = useState("");
  const [planLimit, setPlanLimit] = useState("1000");
  const [minMergeConfidence, setMinMergeConfidence] = useState("0.995");
  const [minDistinctConfidence, setMinDistinctConfidence] = useState("0.995");
  const [rawActions, setRawActions] = useState("");
  const [result, setResult] = useState<ReviewPackageActionImportResult | null>(
    null,
  );
  const [busyMode, setBusyMode] = useState<"validate" | "apply" | null>(null);
  const [planning, setPlanning] = useState(false);

  const parsed = useMemo(() => parseActionRows(rawActions), [rawActions]);
  const canSubmit = Boolean(
    projectId && parsed.ok && parsed.rows.length > 0 && !busyMode,
  );
  const canApply =
    canSubmit &&
    result?.verdict === "dry_run_pass" &&
    (result.stats.valid ?? 0) > 0 &&
    (result.stats.valid ?? 0) === parsed.rows.length;

  async function planFromModelEvidence() {
    if (!projectId || planning || busyMode) return;
    const limit = Number(planLimit);
    const mergeConfidence = Number(minMergeConfidence);
    const distinctConfidence = Number(minDistinctConfidence);
    if (!Number.isInteger(limit) || limit < 1 || limit > MAX_ACTION_ROWS) {
      toast.error(
        i18nT("Plan limit must be 1-{value0}.", {
          value0: MAX_ACTION_ROWS.toLocaleString(getActiveLocale()),
        }),
      );
      return;
    }
    if (
      !Number.isFinite(mergeConfidence) ||
      !Number.isFinite(distinctConfidence) ||
      mergeConfidence < 0 ||
      mergeConfidence > 1 ||
      distinctConfidence < 0 ||
      distinctConfidence > 1
    ) {
      toast.error(i18nT("Confidence thresholds must be between 0 and 1."));
      return;
    }
    const packageId = batchId.trim() || "lodge-model-review-compression";
    setPlanning(true);
    try {
      const response = await apiFetch<ReviewPackageActionPlanResult>(
        "/admin/entity-resolution-decisions/review-package-actions/plan",
        {
          method: "POST",
          body: JSON.stringify({
            project_id: projectId,
            package_id: packageId,
            limit,
            min_merge_confidence: mergeConfidence,
            min_distinct_confidence: distinctConfidence,
          }),
        },
      );
      setBatchId(packageId);
      setRawActions(
        response.actions.map((row) => JSON.stringify(row)).join("\n"),
      );
      setResult(null);
      toast.success(
        i18nT("Planned {value0} model-backed review actions", {
          value0: (response.stats.planned ?? 0).toLocaleString(
            getActiveLocale(),
          ),
        }),
      );
      if ((response.stats.planned ?? 0) === 0) {
        toast.info(
          i18nT(
            "No eligible high-confidence model verdicts found in the proposed review band.",
          ),
        );
      }
    } catch (err) {
      toast.error(
        err instanceof Error
          ? err.message
          : i18nT("Failed to plan review actions"),
      );
    } finally {
      setPlanning(false);
    }
  }

  async function submit(apply: boolean) {
    if (!parsed.ok) {
      toast.error(parsed.error);
      return;
    }
    if (parsed.rows.length > MAX_ACTION_ROWS) {
      toast.error(
        i18nT("Batch limit is {value0} actions.", {
          value0: MAX_ACTION_ROWS.toLocaleString(getActiveLocale()),
        }),
      );
      return;
    }
    if (apply) {
      const ok = await confirmApply(
        `Apply ${parsed.rows.length.toLocaleString(getActiveLocale())} validated review actions? This will merge or reject entity-resolution decisions for the selected project.`,
      );
      if (!ok) return;
    }
    setBusyMode(apply ? "apply" : "validate");
    try {
      const response = await apiFetch<ReviewPackageActionImportResult>(
        "/admin/entity-resolution-decisions/review-package-actions/import",
        {
          method: "POST",
          body: JSON.stringify({
            project_id: projectId,
            actions: parsed.rows,
            apply,
            batch_id: batchId.trim() || null,
          }),
        },
      );
      setResult(response);
      if (response.errors.length > 0) {
        toast.error(
          i18nT("{value0} failed: {value1} row error(s)", {
            value0: apply ? i18nT("Apply") : i18nT("Validation"),
            value1: response.errors.length.toLocaleString(getActiveLocale()),
          }),
        );
      } else {
        toast.success(
          apply
            ? i18nT("Applied {value0} review actions", {
                value0: (response.stats.applied ?? 0).toLocaleString(
                  getActiveLocale(),
                ),
              })
            : i18nT("Validated {value0} review actions", {
                value0: (response.stats.valid ?? 0).toLocaleString(
                  getActiveLocale(),
                ),
              }),
        );
      }
      if (response.applied) await onImported();
    } catch (err) {
      toast.error(
        err instanceof Error
          ? err.message
          : i18nT("Review action import failed"),
      );
    } finally {
      setBusyMode(null);
    }
  }

  return (
    <section className="rounded border border-border bg-background p-3">
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <IconUpload size={16} className="text-muted-foreground" />
        <p className="text-xs font-medium text-muted-foreground">
          {i18nT("Compressed review import")}
        </p>
        <Badge variant="outline" className="font-mono">
          {parsed.ok
            ? parsed.rows.length.toLocaleString(getActiveLocale())
            : i18nT("invalid")}{" "}
          / {MAX_ACTION_ROWS.toLocaleString(getActiveLocale())}
        </Badge>
      </div>
      <p className="mb-2 text-xs text-muted-foreground">
        {i18nT(
          "Generate actions from Lodge model evidence or paste LLM-reviewed action JSONL from a review package. Lodge validates every row against live proposed decisions first; apply only runs after a clean dry run.",
        )}
      </p>
      <div className="mb-3 rounded border border-border bg-muted/20 p-2">
        <div className="mb-2 flex flex-wrap items-center gap-2">
          <p className="text-xs font-medium">
            {i18nT("Plan from stored M3/adjudication evidence")}
          </p>
          <Button
            variant="outline"
            size="sm"
            className="ml-auto"
            disabled={!projectId || planning || Boolean(busyMode)}
            onClick={planFromModelEvidence}
          >
            {planning ? (
              <IconLoader2 size={14} className="animate-spin" />
            ) : (
              <IconCheck size={14} />
            )}{" "}
            {i18nT("{value0} Generate plan", { value0: " " })}
          </Button>
        </div>
        <div className="grid gap-2 md:grid-cols-3">
          <label className="flex flex-col gap-1">
            <span className="text-xs text-muted-foreground">
              {i18nT("Max actions")}
            </span>
            <input
              className="rounded border border-border bg-background px-2 py-1 text-sm"
              value={planLimit}
              onChange={(event) => setPlanLimit(event.target.value)}
              inputMode="numeric"
            />
          </label>
          <label className="flex flex-col gap-1">
            <span className="text-xs text-muted-foreground">
              {i18nT("Merge confidence floor")}
            </span>
            <input
              className="rounded border border-border bg-background px-2 py-1 text-sm"
              value={minMergeConfidence}
              onChange={(event) => setMinMergeConfidence(event.target.value)}
              inputMode="decimal"
            />
          </label>
          <label className="flex flex-col gap-1">
            <span className="text-xs text-muted-foreground">
              {i18nT("Reject confidence floor")}
            </span>
            <input
              className="rounded border border-border bg-background px-2 py-1 text-sm"
              value={minDistinctConfidence}
              onChange={(event) => setMinDistinctConfidence(event.target.value)}
              inputMode="decimal"
            />
          </label>
        </div>
      </div>
      <div className="grid gap-2 lg:grid-cols-[minmax(0,1fr)_18rem]">
        <label className="flex min-h-48 flex-col gap-1">
          <span className="text-xs text-muted-foreground">
            {i18nT("Action rows")}
          </span>
          <textarea
            className="min-h-48 flex-1 rounded border border-border bg-background px-2 py-1 font-mono text-xs"
            value={rawActions}
            onChange={(event) => {
              setRawActions(event.target.value);
              setResult(null);
            }}
            placeholder='{"package_id":"pkg-001","decision_id":"...","action":"accept_decision","keeper_entity_id":"..."}'
            spellCheck={false}
          />
        </label>
        <div className="space-y-2">
          <label className="flex flex-col gap-1">
            <span className="text-xs text-muted-foreground">
              {i18nT("Batch ID")}
            </span>
            <input
              className="rounded border border-border bg-background px-2 py-1 text-sm"
              value={batchId}
              onChange={(event) => setBatchId(event.target.value)}
              placeholder={i18nT("review-compression-20260617")}
            />
          </label>
          {!parsed.ok && rawActions.trim() && (
            <div className="rounded border border-destructive/30 bg-destructive/10 px-2 py-1 text-xs text-destructive">
              {parsed.error}
            </div>
          )}
          <div className="flex flex-wrap gap-1">
            <Button
              variant="outline"
              size="sm"
              disabled={!canSubmit}
              onClick={() => submit(false)}
            >
              {busyMode === "validate" ? (
                <IconLoader2 size={14} className="animate-spin" />
              ) : (
                <IconCheck size={14} />
              )}{" "}
              {i18nRich("Validate")}
            </Button>
            <Button size="sm" disabled={!canApply} onClick={() => submit(true)}>
              {busyMode === "apply" ? (
                <IconLoader2 size={14} className="animate-spin" />
              ) : (
                <IconUpload size={14} />
              )}{" "}
              {i18nRich("Apply clean batch")}
            </Button>
          </div>
          {result && <ImportResultSummary result={result} />}
        </div>
      </div>
    </section>
  );
}

function ImportResultSummary({
  result,
}: {
  result: ReviewPackageActionImportResult;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const hasErrors = result.errors.length > 0;
  return (
    <div className="rounded border border-border bg-muted/20 px-2 py-2 text-xs">
      <div className="mb-2 flex items-center gap-2">
        {hasErrors ? (
          <IconAlertTriangle size={14} className="text-destructive" />
        ) : (
          <IconCheck
            size={14}
            className="text-emerald-600 dark:text-emerald-400"
          />
        )}
        <span className="font-medium">{result.verdict.replace(/_/g, " ")}</span>
        <span className="ml-auto text-muted-foreground">
          {result.applied ? i18nT("applied") : i18nT("dry run")}
        </span>
      </div>
      <div className="grid grid-cols-3 gap-1">
        <MiniMetric label={defineSourceText("Rows")} value={result.stats.rows ?? 0} />
        <MiniMetric label={defineSourceText("Valid")} value={result.stats.valid ?? 0} />
        <MiniMetric label={defineSourceText("Applied")} value={result.stats.applied ?? 0} />
      </div>
      {hasErrors && (
        <div className="mt-2 max-h-28 overflow-y-auto rounded border border-destructive/20 bg-background px-2 py-1 text-destructive">
          {result.errors.slice(0, 8).map((error, index) => (
            <p key={index}>
              {i18nRich("row {value0}: {value1}", {
                value0: String(error.line ?? error.row_index ?? "?"),
                value1: String(error.error ?? i18nT("invalid")),
              })}
            </p>
          ))}
          {result.errors.length > 8 && (
            <p>
              {i18nRich("+ {value0} more error(s)", {
                value0: (result.errors.length - 8).toLocaleString(
                  getActiveLocale(),
                ),
              })}
            </p>
          )}
        </div>
      )}
    </div>
  );
}

function MiniMetric({ label, value }: { label: string; value: number }) {
  return (
    <div className="min-w-0 border-l border-border/80 px-3 py-1">
      <div className="truncate text-caption font-medium text-muted-foreground">
        {label}
      </div>
      <div className="mt-0.5 truncate font-mono text-sm font-semibold leading-5">
        {value.toLocaleString(getActiveLocale())}
      </div>
    </div>
  );
}

type ParseResult =
  | { ok: true; rows: ReviewPackageActionRow[] }
  | { ok: false; rows: []; error: string };

function parseActionRows(raw: string): ParseResult {
  const trimmed = raw.trim();
  if (!trimmed) return { ok: true, rows: [] };
  try {
    const parsed = JSON.parse(trimmed) as unknown;
    return rowsFromParsedJson(parsed);
  } catch {
    return parseJsonLines(trimmed);
  }
}

function rowsFromParsedJson(parsed: unknown): ParseResult {
  const candidate =
    parsed &&
    typeof parsed === "object" &&
    !Array.isArray(parsed) &&
    "actions" in parsed
      ? (parsed as { actions?: unknown }).actions
      : parsed;
  if (candidate && typeof candidate === "object" && !Array.isArray(candidate)) {
    return normalizeRows([candidate]);
  }
  if (!Array.isArray(candidate)) {
    return {
      ok: false,
      rows: [],
      error: defineSourceText("Expected a JSON array or JSONL rows."),
    };
  }
  return normalizeRows(candidate);
}

function parseJsonLines(trimmed: string): ParseResult {
  const rows: unknown[] = [];
  const lines = trimmed.split(/\r?\n/).filter((line) => line.trim().length > 0);
  for (const [index, line] of lines.entries()) {
    try {
      rows.push(JSON.parse(line) as unknown);
    } catch {
      return {
        ok: false,
        rows: [],
        error: defineSourceText("Line {value0} is not valid JSON.", { value0: index + 1 }),
      };
    }
  }
  return normalizeRows(rows);
}

function normalizeRows(rows: unknown[]): ParseResult {
  if (rows.length > MAX_ACTION_ROWS) {
    return {
      ok: false,
      rows: [],
      error: defineSourceText("Batch limit is {value0} action rows.", { value0: MAX_ACTION_ROWS.toLocaleString(getActiveLocale()) }),
    };
  }
  const normalized: ReviewPackageActionRow[] = [];
  for (const [index, row] of rows.entries()) {
    if (!row || typeof row !== "object" || Array.isArray(row)) {
      return {
        ok: false,
        rows: [],
        error: defineSourceText("Row {value0} is not an object.", { value0: index + 1 }),
      };
    }
    const record = row as Record<string, unknown>;
    if (typeof record.package_id !== "string" || !record.package_id.trim()) {
      return {
        ok: false,
        rows: [],
        error: defineSourceText("Row {value0} is missing package_id.", { value0: index + 1 }),
      };
    }
    if (typeof record.decision_id !== "string" || !record.decision_id.trim()) {
      return {
        ok: false,
        rows: [],
        error: defineSourceText("Row {value0} is missing decision_id.", { value0: index + 1 }),
      };
    }
    if (typeof record.action !== "string" || !record.action.trim()) {
      return {
        ok: false,
        rows: [],
        error: defineSourceText("Row {value0} is missing action.", { value0: index + 1 }),
      };
    }
    normalized.push(record as unknown as ReviewPackageActionRow);
  }
  return { ok: true, rows: normalized };
}
