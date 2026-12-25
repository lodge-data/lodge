import { dispatchWithConnection } from "./appConnectionBridge";
import type { RequestConnection } from "@/modules/admin/connectors/contextualConnection";
import { apiFetch } from "@/api/client";
import { getViewAs } from "@/api/viewAs";
import { readSessionUser } from "@/providers/AuthProvider";
import {
  parseViewer,
  type ViewerLinkedRecordWire,
  type ViewerUser,
} from "../../../../sdks/typescript/src/viewer";
import type { AppRpcRequest } from "./appPreviewProtocol";
import {
  APP_CAPABILITY_RPC_UNHANDLED,
  dispatchAppCapabilityRpc,
} from "./appCapabilityBridge";
import {
  APP_NETWORK_EMBED_RPC_UNHANDLED,
  dispatchAppNetworkEmbedRpc,
  type AppEmbeddedNetworkHost,
} from "./appEmbeddedNetwork";
import { isAppApiRpcMethod } from "./appApiProxyBridge";
import {
  dispatchAppApiBinaryRpc,
  dispatchAppApiUploadRpc,
  isAppApiBinaryRpcMethod,
  isAppApiUploadRpcMethod,
} from "./appApiBinaryBridge";
import {
  parseAppRuntimeContext,
  type AppRuntimeContext,
} from "./appRuntimeContext";
import { createdPendingOperationRunId } from "./appOperationApprovalRequest";
import { notifyBranchWritebackPreview } from "./branchWritebackPreviewToast";
import { warnNotApplied } from "@/modules/operations/notAppliedToast";
import { previewSourceProjects } from "./appPreviewSources";

type JsonObject = Record<string, unknown>;

export class AppRequestValidationError extends Error {}

export function invalid(message: string): never {
  throw new AppRequestValidationError(message);
}

function assertKnownOptions(
  args: JsonObject,
  method: string,
  allowed: readonly string[],
): void {
  const known = new Set(allowed);
  for (const key of Object.keys(args)) {
    if (!known.has(key)) invalid(`Unknown ${method} option: ${key}`);
  }
}

function objectArgs(value: unknown): JsonObject {
  if (value == null) return {};
  if (typeof value !== "object" || Array.isArray(value)) {
    invalid("SDK options must be an object.");
  }
  return value as JsonObject;
}

/** The Lodge user previewing the app, or null under view-as. */
async function previewUser(): Promise<ViewerUser | null> {
  if (getViewAs()) return null;
  const user = await readSessionUser();
  return user
    ? { id: user.user_id, displayName: user.display_name, email: user.email }
    : null;
}

export async function dispatchRpc(
  projectId: string,
  request: AppRpcRequest,
  signal: AbortSignal,
  onContext?: (context: AppRuntimeContext) => void,
  embeddedNetworkHost?: AppEmbeddedNetworkHost,
  onOperationApprovalRequired?: (runId: string) => void,
  workspaceId?: string,
  onConnectionRequired?: RequestConnection,
): Promise<unknown> {
  if (request.method === "refreshData") {
    if (Object.keys(objectArgs(request.args)).length) {
      invalid("refreshData takes no options.");
    }
    return null;
  }
  if (request.method === "publishContext") {
    const context = parseAppRuntimeContext(request.args);
    onContext?.(context);
    return null;
  }
  if (request.method === "viewer") {
    if (Object.keys(objectArgs(request.args)).length) {
      invalid("getViewer takes no options.");
    }
    // The workspace preview runs for a Lodge user, not for one of the app's
    // own signed-in users, so the app holds no sign-in, subject, claims or
    // keys here (signedIn stays false). It does learn which Lodge user is
    // previewing, in the shape a published app gets for a signed-in Lodge
    // user, so a sign-off or note it writes can name them. Under view-as the
    // app runs for the viewed person, never the administrator, so it gets no
    // user then. The author sees every tile, whatever audience it declares,
    // and the records linked to them (to the viewed person, under view-as)
    // so the app can personalize. It also reads the source projects the
    // published app reads that the previewing person reads too, so sources()
    // matches the published app.
    const [{ linked_records }, sourceProjectIds, user] = await Promise.all([
      apiFetch<{ linked_records: ViewerLinkedRecordWire[] }>(
        `/projects/${encodeURIComponent(projectId)}/access/me/linked-records`,
        { signal },
      ),
      previewSourceProjects(workspaceId),
      previewUser(),
    ]);
    return {
      ...parseViewer({
        signed_in: false,
        linked_records,
        source_project_ids: [...sourceProjectIds],
      }),
      preview: true,
      user,
    };
  }
  if (request.method === "signOut") {
    invalid("signOut is available in a published app, not in the preview.");
  }
  if (request.method === "guardianConsent") {
    invalid("Guardian consent is available in a published app, not in the preview.");
  }
  const embeddedNetworkResult = await dispatchAppNetworkEmbedRpc(
    request.method,
    request.args,
    embeddedNetworkHost,
  );
  if (embeddedNetworkResult !== APP_NETWORK_EMBED_RPC_UNHANDLED) {
    return embeddedNetworkResult;
  }
  const capabilityResult = await dispatchAppCapabilityRpc(
    projectId,
    request.method,
    request.args,
    signal,
  );
  if (capabilityResult !== APP_CAPABILITY_RPC_UNHANDLED) {
    return capabilityResult;
  }
  if (isAppApiRpcMethod(request.method)) {
    const result = await dispatchWithConnection(
      projectId,
      request.args,
      signal,
      workspaceId,
      onConnectionRequired,
      onOperationApprovalRequired,
    );
    const runId = createdPendingOperationRunId(request.args, result);
    if (runId) onOperationApprovalRequired?.(runId);
    notifyBranchWritebackPreview(result);
    // Reads return finished runs too; only the request that ran one warns.
    if ((request.args as JsonObject | null)?.method === "POST") {
      warnNotApplied(result);
    }
    return result;
  }
  if (isAppApiBinaryRpcMethod(request.method)) {
    return dispatchAppApiBinaryRpc(
      projectId,
      request.args,
      signal,
      workspaceId,
    );
  }
  if (isAppApiUploadRpcMethod(request.method)) {
    return dispatchAppApiUploadRpc(
      projectId,
      request.args,
      signal,
      workspaceId,
    );
  }
  const args = objectArgs(request.args);
  switch (request.method) {
    case "getOutbox": {
      assertKnownOptions(args, request.method, ["before"]);
      const params = new URLSearchParams({ project_id: projectId });
      if (typeof args.before === "string") params.set("before", args.before);
      return apiFetch<JsonObject>(`/app-workspaces/outbox?${params}`, { signal });
    }
    case "updateOutbox": {
      assertKnownOptions(args, request.method, ["body"]);
      const params = new URLSearchParams({ project_id: projectId });
      return apiFetch<JsonObject>(`/app-workspaces/outbox?${params}`, {
        method: "POST",
        body: JSON.stringify(args.body),
        signal,
      });
    }
    case "searchAddresses": {
      assertKnownOptions(args, "searchAddresses", ["query"]);
      if (typeof args.query !== "string") invalid("Enter an address to search.");
      const params = new URLSearchParams({ project_id: projectId });
      return apiFetch<{ label: string; latitude: number; longitude: number }[]>(
        `/app-workspaces/address-search?${params}`,
        { method: "POST", body: JSON.stringify({ query: args.query }), signal },
      );
    }
    case "fetch": {
      assertKnownOptions(args, "fetch", ["url", "method", "headers", "body"]);
      // Shape only. Which hosts may be reached, which headers may be set, and
      // how large a response may be are decided on the server against the
      // project's egress allowlist. A check here would be advisory at best:
      // this code runs in the operator's tab alongside the app it guards.
      if (typeof args.url !== "string" || !args.url.trim()) {
        invalid("fetch requires a url.");
      }
      const params = new URLSearchParams({ project_id: projectId });
      return apiFetch<JsonObject>(`/app-workspaces/fetch?${params}`, {
        method: "POST",
        body: JSON.stringify({
          url: args.url,
          method: args.method ?? "GET",
          headers: args.headers ?? {},
          body: args.body ?? null,
        }),
        signal,
      });
    }
    default:
      invalid(`Unsupported SDK method: ${request.method}`);
  }
}
