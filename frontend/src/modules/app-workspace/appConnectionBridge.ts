import { apiFetch } from "@/api/client";
import { AppApiFailureError, dispatchAppApiRpc } from "./appApiProxyBridge";
import {
  parseConnectionRequirement,
  type RequestConnection,
} from "@/modules/admin/connectors/contextualConnection";

/** Retry only a proposal refused before creation. Never replay an execution. */
export async function dispatchWithConnection(
  projectId: string,
  args: unknown,
  signal: AbortSignal,
  workspaceId?: string,
  requestConnection?: RequestConnection,
  onApprovalRequired?: (runId: string) => void,
): Promise<unknown> {
  try {
    return await dispatchAppApiRpc(projectId, args, signal, workspaceId);
  } catch (error) {
    const request = args as {
      method?: unknown;
      path?: unknown;
      body?: unknown;
    } | null;
    const details =
      error instanceof AppApiFailureError
        ? (error.details as { connection?: unknown } | null)
        : null;
    const requirement = parseConnectionRequirement(details?.connection);
    const existingRun =
      typeof request?.path === "string"
        ? /^\/ontology\/operation-runs\/([0-9a-f-]+)\/(?:approve|execute)$/.exec(
            request.path,
          )?.[1]
        : undefined;
    const proposal = request?.path === "/ontology/operation-runs";
    if (
      !(error instanceof AppApiFailureError) ||
      error.code !== "connection_required" ||
      error.status !== 409 ||
      request?.method !== "POST" ||
      (!proposal && !existingRun) ||
      !requestConnection ||
      !requirement ||
      (proposal &&
        (!request.body ||
          typeof request.body !== "object" ||
          Array.isArray(request.body)))
    )
      throw error;
    const connectorId = await requestConnection(requirement, signal);
    if (!connectorId || signal.aborted) throw error;
    if (existingRun) {
      await apiFetch(
        `/ontology/operation-runs/${existingRun}/connection?project_id=${encodeURIComponent(projectId)}`,
        {
          method: "PATCH",
          signal,
          body: JSON.stringify({ connector_id: connectorId }),
        },
      );
      onApprovalRequired?.(existingRun);
      throw new AppApiFailureError(
        "Connection ready. Review and approve this action again.",
        {
          code: "connection_repaired",
          status: 409,
          reportAsPreviewError: false,
        },
      );
    }
    return dispatchAppApiRpc(
      projectId,
      {
        ...request,
        body: {
          ...(request.body as Record<string, unknown>),
          connector_id: connectorId,
        },
      },
      signal,
      workspaceId,
    );
  }
}
