import { defineSourceText } from "@/lib/i18n";
import { handleResponse } from "@/api/response";
import { createdPendingOperationRunId, existingPendingOperationRunId } from "./appOperationApprovalRequest";
import { AppApiFailureError, appApiFailure } from "./appApiErrors";
import { UUID_PATTERN } from "./appRuntimeContext";
import type { PublicAppTransport } from "./publicAppBridge";

/** A host UI selection, never proof of access or permission to decide. */
export function reviewFailureRunId(request: unknown, error: AppApiFailureError): string | null {
  const existing = existingPendingOperationRunId(request, error.details);
  if (existing && UUID_PATTERN.test(existing)) return existing;
  if (![403, 404, 409].includes(error.status ?? 0)) return null;
  const path = request && typeof request === "object" ? (request as { path?: unknown }).path : null;
  if (typeof path !== "string") return null;
  const match = /^\/ontology\/operation-runs\/([^/]+)\/(approve|cancel|request-revision|parameters|target-properties)$/.exec(path);
  return match && UUID_PATTERN.test(match[1]) ? match[1] : null;
}

/** Observe a copy for host review; the caller still receives the original response. */
export async function observePublicOperation(
  response: Response,
  request: unknown,
  onReview?: (runId: string) => void,
): Promise<void> {
  if (!onReview || !request || typeof request !== "object") return;
  const { method, path } = request as { method?: unknown; path?: unknown };
  if (method === "GET" || typeof path !== "string" ||
      !path.startsWith("/ontology/operation-runs")) return;
  try {
    const result = await handleResponse<unknown>(response.clone());
    const pending = createdPendingOperationRunId(request, result);
    if (pending && UUID_PATTERN.test(pending)) onReview(pending);
  } catch (error) {
    // Refusals remain on the original response; this only selects native review.
    const failure = appApiFailure(error);
    if (failure instanceof AppApiFailureError) {
      const runId = reviewFailureRunId(request, failure);
      if (runId) onReview(runId);
    }
  }
}

/** Resolve the publication's actual project; an app-supplied project is never used. */
export async function publicReviewScope(
  transport: PublicAppTransport,
  runId: string,
  signal: AbortSignal,
): Promise<{ projectId: string; tenantId: string | null }> {
  if (!UUID_PATTERN.test(runId)) throw new Error(defineSourceText("This action is not available."));
  const path = transport.operationRoutes.resolve("GET", `/ontology/operation-runs/${runId}`);
  if (!path) throw new Error(defineSourceText("This action is not available."));
  const row = await handleResponse<{ id: string; project_id: string; tenant_id: unknown; project_branch_id: unknown }>(
    await transport.sendOperation(path, { signal }),
  );
  if (!row || row.id !== runId || typeof row.project_id !== "string" || !UUID_PATTERN.test(row.project_id) ||
      !Object.hasOwn(row, "tenant_id") || row.project_branch_id !== null ||
      !(row.tenant_id === null || typeof row.tenant_id === "string" && UUID_PATTERN.test(row.tenant_id))) {
    throw new Error(defineSourceText("This action is not available."));
  }
  return { projectId: row.project_id, tenantId: row.tenant_id };
}

const PENDING = "lodge.public-app-review:";

export function rememberPublicReview(link: string, runId: string): void {
  if (!UUID_PATTERN.test(runId)) return;
  try { sessionStorage.setItem(PENDING + link, runId); } catch { /* Storage may be disabled. */ }
}

export function readPublicReview(link: string): string | null {
  try {
    const runId = sessionStorage.getItem(PENDING + link);
    return runId && UUID_PATTERN.test(runId) ? runId : null;
  } catch { return null; }
}

export function clearPublicReview(link: string): void {
  try { sessionStorage.removeItem(PENDING + link); } catch { /* Storage may be disabled. */ }
}
