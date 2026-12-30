import { apiFetch } from "@/api/client";
import type { AppPreviewStep } from "./appPreviewProtocol";
import type { AppTimingReport } from "./appTimingAggregator";
import type {
  AppIdeSession,
  AppIdeSessionStatus,
  AppWorkspaceRead,
} from "./types";

/** The app's source, without the review of where its edits are written: that
 * review can take seconds, and an app must not wait for it to open. */
export function fetchAppWorkspaceSource(
  workspaceId: string,
  signal?: AbortSignal,
): Promise<AppWorkspaceRead> {
  return apiFetch<AppWorkspaceRead>(
    `/app-workspaces/${workspaceId}?with_review=false`,
    { signal },
  );
}

export function fetchAppWorkspace(
  workspaceId: string,
  signal?: AbortSignal,
): Promise<AppWorkspaceRead> {
  return apiFetch<AppWorkspaceRead>(`/app-workspaces/${workspaceId}`, {
    signal,
  });
}

export function createAppIdeSession(
  workspaceId: string,
): Promise<AppIdeSession> {
  return apiFetch<AppIdeSession>(`/app-workspaces/${workspaceId}/ide-sessions`, {
    method: "POST",
  });
}

export function saveAppIdeSession(
  workspaceId: string,
  sessionId: string,
): Promise<AppWorkspaceRead> {
  return apiFetch<AppWorkspaceRead>(
    `/app-workspaces/${workspaceId}/ide-sessions/${sessionId}/save`,
    { method: "POST" },
  );
}

export function fetchAppIdeSessionStatus(
  workspaceId: string,
  sessionId: string,
  signal?: AbortSignal,
): Promise<AppIdeSessionStatus> {
  return apiFetch<AppIdeSessionStatus>(
    `/app-workspaces/${workspaceId}/ide-sessions/${sessionId}`,
    { signal },
  );
}

export function closeAppIdeSession(
  workspaceId: string,
  sessionId: string,
): Promise<void> {
  return apiFetch<void>(
    `/app-workspaces/${workspaceId}/ide-sessions/${sessionId}`,
    { method: "DELETE" },
  );
}

/**
 * Report what the preview observed to the backend, where the agent can read it.
 * Best effort: a failure here must never disturb the preview the operator is
 * watching, so the caller ignores rejections.
 */
export function reportAppDiagnostics(
  workspaceId: string,
  report: Record<string, unknown>,
): Promise<{ stored: boolean }> {
  return apiFetch<{ stored: boolean }>(
    `/app-workspaces/${workspaceId}/diagnostics`,
    { method: "POST", body: JSON.stringify(report), preservesReads: true },
  );
}

export interface AppPreviewRunRequest {
  revision: number;
  steps?: AppPreviewStep[];
}

/**
 * Claim the preview run the agent queued for this workspace, if any. At most
 * one browser receives each request; the rest get ``null``.
 */
export function claimAppPreviewRequest(
  workspaceId: string,
): Promise<{ request: AppPreviewRunRequest | null }> {
  return apiFetch<{ request: AppPreviewRunRequest | null }>(
    `/app-workspaces/${workspaceId}/preview-requests/claim`,
    { method: "POST" },
  );
}

/**
 * Report the latency aggregates an app host measured since its last report.
 * Aggregates only (see appTimingAggregator): route templates, counts, sizes and
 * histograms. Best effort; the caller drops the sample on failure.
 */
export function reportAppTimings(
  workspaceId: string,
  report: AppTimingReport,
): Promise<{ stored: boolean }> {
  return apiFetch<{ stored: boolean }>(
    `/app-workspaces/${workspaceId}/timings`,
    { method: "POST", body: JSON.stringify(report), preservesReads: true },
  );
}
