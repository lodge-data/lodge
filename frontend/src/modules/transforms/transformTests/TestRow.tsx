import {
  IconAlertTriangle,
  IconChevronDown,
  IconChevronRight,
  IconLoader2,
  IconPlayerPlay,
  IconTrash,
} from "@tabler/icons-react";
import { useEffect, useRef, useState } from "react";
import {
  deleteTransformTest,
  fetchTransformTest,
  runTransformTest,
  type TransformTestRead,
  type TransformTestSummary,
} from "../api";
import { OutcomeBadge } from "./OutcomeBadge";
import { TestResultPanel } from "./TestResultPanel";
import { defineSourceText, useI18n, getActiveLocale } from "@/lib/i18n";

export function TestRow({
  test,
  transformId,
  onDelete,
  onRanTest,
}: {
  test: TransformTestSummary;
  transformId: string;
  onDelete: (id: string) => void;
  onRanTest: (result: TransformTestRead) => void;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const [running, setRunning] = useState(false);
  const [runResult, setRunResult] = useState<TransformTestRead | null>(null);
  const [runError, setRunError] = useState<string | null>(null);
  const [deleting, setDeleting] = useState(false);
  const [confirmingDelete, setConfirmingDelete] = useState(false);
  const [deleteError, setDeleteError] = useState<string | null>(null);
  const [detailsOpen, setDetailsOpen] = useState(false);
  const [detailsLoading, setDetailsLoading] = useState(false);
  const [detailsError, setDetailsError] = useState<string | null>(null);
  const [detailsResult, setDetailsResult] = useState<TransformTestRead | null>(
    null,
  );
  const abortRef = useRef<AbortController | null>(null);
  const detailsAbortRef = useRef<AbortController | null>(null);

  useEffect(() => {
    return () => {
      abortRef.current?.abort();
      detailsAbortRef.current?.abort();
    };
  }, []);

  async function handleRun() {
    abortRef.current?.abort();
    const ctrl = new AbortController();
    abortRef.current = ctrl;
    setRunning(true);
    setRunResult(null);
    setRunError(null);
    setDetailsError(null);
    try {
      const result = await runTransformTest(transformId, test.id, ctrl.signal);
      setRunResult(result);
      setDetailsResult(result);
      setDetailsOpen(
        result.last_outcome === "fail" || result.last_outcome === "error",
      );
      onRanTest(result);
    } catch (err: unknown) {
      if (err instanceof Error && err.name === "AbortError") return;
      setRunError(err instanceof Error ? err.message : defineSourceText("Run failed"));
    } finally {
      setRunning(false);
    }
  }

  async function handleDelete() {
    if (!confirmingDelete) {
      setConfirmingDelete(true);
      setDeleteError(null);
      return;
    }
    setDeleting(true);
    try {
      await deleteTransformTest(transformId, test.id);
      onDelete(test.id);
    } catch (err: unknown) {
      setDeleteError(err instanceof Error ? err.message : defineSourceText("Delete failed"));
      setDeleting(false);
    }
  }

  async function handleToggleDetails() {
    if (detailsOpen) {
      setDetailsOpen(false);
      return;
    }
    setDetailsOpen(true);
    if (runResult || detailsResult) return;

    detailsAbortRef.current?.abort();
    const ctrl = new AbortController();
    detailsAbortRef.current = ctrl;
    setDetailsLoading(true);
    setDetailsError(null);
    try {
      setDetailsResult(
        await fetchTransformTest(transformId, test.id, ctrl.signal),
      );
    } catch (err: unknown) {
      if (err instanceof Error && err.name === "AbortError") return;
      setDetailsError(
        err instanceof Error ? err.message : defineSourceText("Failed to load details"),
      );
    } finally {
      setDetailsLoading(false);
    }
  }

  const displayOutcome = runResult?.last_outcome ?? test.last_outcome;
  const displayRunAt = runResult?.last_run_at ?? test.last_run_at;
  const resultForDetails = runResult ?? detailsResult;
  const canShowDetails =
    displayOutcome === "fail" || displayOutcome === "error";

  return (
    <li className="flex flex-col gap-2 rounded border bg-card p-3">
      <div className="flex items-start justify-between gap-2">
        <div className="flex flex-col gap-0.5 min-w-0">
          <div className="flex items-center gap-2 flex-wrap">
            <span className="font-medium text-sm">{test.name}</span>
            <OutcomeBadge outcome={displayOutcome} />
          </div>
          {test.description && (
            <span className="text-xs text-muted-foreground line-clamp-1">
              {test.description}
            </span>
          )}
          <div className="text-caption text-muted-foreground">
            {i18nT(
              "{inputCount, plural, one {# input slot} other {# input slots}} · {rowCount, plural, one {# expected row} other {# expected rows}}",
              {
                inputCount: test.fixture_input_count,
                rowCount: test.expected_row_count,
              },
            )}{" "}
            {displayRunAt && (
              <>
                {" "}
                {i18nT("· last run")}
                {new Date(displayRunAt).toLocaleString(getActiveLocale())}
              </>
            )}
          </div>
        </div>
        <div className="flex shrink-0 flex-wrap justify-end gap-1">
          {canShowDetails && (
            <button
              onClick={handleToggleDetails}
              disabled={detailsLoading || deleting}
              aria-expanded={detailsOpen}
              aria-label={i18nT("{value0} failure details for {value1}", {
                value0: detailsOpen ? i18nT("Hide") : i18nT("Show"),
                value1: test.name,
              })}
              className="rounded border px-2 py-1 text-xs hover:bg-surface-hover disabled:opacity-50 flex items-center gap-1"
            >
              {detailsLoading ? (
                <IconLoader2 size={12} className="animate-spin" aria-hidden />
              ) : detailsOpen ? (
                <IconChevronDown size={12} aria-hidden />
              ) : (
                <IconChevronRight size={12} aria-hidden />
              )}{" "}
              {i18nRich("Details")}
            </button>
          )}
          <button
            onClick={handleRun}
            disabled={running || deleting}
            aria-label={i18nT("Run test {value0}", { value0: test.name })}
            className="rounded border px-2 py-1 text-xs hover:bg-surface-hover disabled:opacity-50 flex items-center gap-1"
          >
            {running ? (
              <IconLoader2 size={12} className="animate-spin" aria-hidden />
            ) : (
              <IconPlayerPlay size={12} aria-hidden />
            )}
            {running ? i18nT("Running...") : i18nT("Run")}
          </button>
          <button
            onClick={handleDelete}
            disabled={deleting || running}
            aria-label={
              confirmingDelete
                ? i18nT("Confirm delete test {value0}", { value0: test.name })
                : i18nT("Delete test {value0}", { value0: test.name })
            }
            className="rounded border px-2 py-1 text-xs text-destructive hover:bg-destructive/10 disabled:opacity-50 flex items-center gap-1"
          >
            {deleting ? (
              <IconLoader2 size={12} className="animate-spin" aria-hidden />
            ) : (
              <IconTrash size={12} aria-hidden />
            )}
            {confirmingDelete ? i18nT("Confirm") : null}
          </button>
          {confirmingDelete && !deleting && (
            <button
              onClick={() => {
                setConfirmingDelete(false);
                setDeleteError(null);
              }}
              className="rounded border px-2 py-1 text-xs hover:bg-surface-hover"
            >
              {i18nT("Cancel")}
            </button>
          )}
        </div>
      </div>
      {runError && (
        <div className="rounded border border-destructive/40 bg-destructive/10 p-2 text-xs text-destructive">
          {runError}
        </div>
      )}
      {deleteError && (
        <div className="rounded border border-destructive/40 bg-destructive/10 p-2 text-xs text-destructive">
          {deleteError}
        </div>
      )}
      {detailsError && (
        <div className="flex items-start gap-2 rounded border border-destructive/40 bg-destructive/10 p-2 text-xs text-destructive">
          <IconAlertTriangle
            size={14}
            className="mt-0.5 shrink-0"
            aria-hidden
          />
          <span>{detailsError}</span>
        </div>
      )}
      {runResult && !canShowDetails && <TestResultPanel result={runResult} />}
      {detailsOpen && resultForDetails && (
        <TestResultPanel result={resultForDetails} />
      )}
    </li>
  );
}
