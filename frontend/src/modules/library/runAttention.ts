import { useCallback } from "react";
import { apiFetch } from "@/api/client";
import { getWorkspaceOpenPath } from "@/hooks/workspaceOpenPath";
import { usePolledFetch, type PolledFetchState } from "@/hooks/usePolledFetch";
import { connectionHref } from "@/modules/connections/connectionLinks";
import { useProjectBranch } from "@/modules/branches/ProjectBranchContext";
import type { useI18n } from "@/lib/i18n";

export type Translate = ReturnType<typeof useI18n>["t"];

/**
 * Where a failure sits: still counting toward the badge, older than the
 * server's stale window, or dismissed by someone until it fails again.
 */
export type AttentionState = "active" | "older" | "dismissed";

/** One source whose latest run failed, as the server judges it. */
export interface AttentionItem {
  source_key: string;
  state: AttentionState;
  kind: string;
  label: string | null;
  status: string;
  /** What happened and what to do, worded by the server. */
  reason: string | null;
  /** The stored error the reason was worded from, when they differ. */
  detail: string | null;
  occurred_at: string | null;
  source_id: string | null;
  run_id: string | null;
  failed_items: number;
  error_kind: string | null;
  needs_reconnect: boolean;
  finished_with_failures: boolean;
}

export interface AttentionPage {
  items: AttentionItem[];
  /** Whether this person may dismiss and restore failures here. */
  can_dismiss: boolean;
  /** A failure whose newest run is older than this many days is "older". */
  stale_after_days: number;
}

export type RunAttention = PolledFetchState<AttentionPage>;

/** The server's cap on source keys per dismiss or restore request. */
const KEYS_PER_REQUEST = 2000;

/** Dismiss or restore failures by source key, in batches the server accepts. */
export async function changeAttention(
  projectId: string,
  action: "dismiss" | "restore",
  sourceKeys: string[],
): Promise<void> {
  const project = encodeURIComponent(projectId);
  for (let start = 0; start < sourceKeys.length; start += KEYS_PER_REQUEST) {
    const init = {
      method: "POST",
      body: JSON.stringify({
        source_keys: sourceKeys.slice(start, start + KEYS_PER_REQUEST),
      }),
    };
    if (action === "dismiss")
      await apiFetch(
        `/projects/${project}/activity/run-health/attention/dismiss`,
        init,
      );
    else
      await apiFetch(
        `/projects/${project}/activity/run-health/attention/restore`,
        init,
      );
  }
}

/** How many failures count toward the tasks badge. */
export function activeAttentionCount(page: AttentionPage | null): number {
  return page?.items.filter((item) => item.state === "active").length ?? 0;
}

/** How often the tasks button rechecks while the page is visible. */
const ATTENTION_POLL_MS = 30_000;

/** The shared title for a count of failing work. */
export function attentionTitle(count: number, i18nT: Translate): string {
  return i18nT(
    "{count, plural, one {# task needs attention} other {# tasks need attention}}",
    { count },
  );
}

/** Where someone goes to see or fix one run or source. */
export function runHref(
  projectId: string,
  kind: string,
  runId: string | null,
  resourceId: string | null,
): string | null {
  if (kind === "pipeline" && resourceId) {
    const base = getWorkspaceOpenPath(
      "workflow_automation",
      projectId,
      resourceId,
    );
    const run = runId ? `&run_id=${encodeURIComponent(runId)}` : "";
    return `${base}&run_pipeline_id=${encodeURIComponent(resourceId)}${run}`;
  }
  if ((kind === "sync" || kind === "connection") && resourceId)
    return connectionHref(projectId, resourceId);
  if (["extraction", "projection", "resolution", "mapping"].includes(kind)) {
    const query = new URLSearchParams({
      map_workspace_id: projectId,
      section: kind === "resolution" ? "resolution" : "extraction",
      tab: "runs",
    });
    if (runId) query.set("run_id", runId);
    return `${getWorkspaceOpenPath("ontology", projectId, projectId)}&${query}`;
  }
  return null;
}

/**
 * The project's failing background work, rechecked while the page is visible
 * and again when the branch changes.
 */
export function useRunAttention(projectId: string): RunAttention {
  const { activeEnvironment } = useProjectBranch();
  const branchId = activeEnvironment?.id ?? "";
  const path = `/projects/${encodeURIComponent(projectId)}/activity/run-health/attention`;
  const fetcher = useCallback(
    (signal: AbortSignal) => apiFetch<AttentionPage>(path, { signal }),
    [path],
  );
  return usePolledFetch(`${path}#${branchId}`, fetcher, ATTENTION_POLL_MS);
}
