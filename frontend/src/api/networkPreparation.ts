import { apiReadScope } from "./readScope";
import { ApiRequestError, handleResponse } from "./response";

export const NETWORK_PREPARATION_EVENT = "lodge:network-preparation";
export interface NetworkPreparation {
  projectId: string;
  path?: string;
  scope: number;
  statusPath?: string;
  signal?: AbortSignal | null;
  request: {
    id: string;
    status: string;
    stage?: string;
    rows_processed?: number;
    rows_total?: number | null;
    last_error?: string | null;
    cancel_requested_at?: string | null;
  };
}

type Read = <T>(path: string, init: RequestInit) => Promise<T>;

function announce(value: NetworkPreparation) {
  if (typeof window !== "undefined") {
    window.dispatchEvent(new CustomEvent(NETWORK_PREPARATION_EVENT, { detail: value }));
  }
}

function current(scope: number, signal?: AbortSignal | null) {
  if (signal?.aborted || scope !== apiReadScope()) {
    throw new DOMException("Network analysis request ended", "AbortError");
  }
}

function pause(signal?: AbortSignal | null): Promise<void> {
  return new Promise((resolve, reject) => {
    const stop = () => {
      clearTimeout(timer);
      reject(new DOMException("Network analysis request ended", "AbortError"));
    };
    const timer = setTimeout(() => {
      signal?.removeEventListener("abort", stop);
      resolve();
    }, 1_000);
    signal?.addEventListener("abort", stop, { once: true });
    if (signal?.aborted) stop();
  });
}

/** Follow only the explicit analysis preparation contract; other 202s keep their shape. */
export async function handleNetworkPreparation<T>(
  response: Response, path: string, init: RequestInit, read: Read,
  scope: number = apiReadScope(),
): Promise<T> {
  if (response.status !== 202) return handleResponse<T>(response);
  const body = await response.clone().json().catch(() => null);
  const detail = body?.detail;
  if (detail?.code !== "network_analysis_pending" || !detail.artifact_request?.id) {
    return handleResponse<T>(response);
  }
  current(scope, init.signal);
  const signal = init.signal ?? new AbortController().signal;
  let request = detail.artifact_request as NetworkPreparation["request"];
  const statusPath = detail.status_path ?? `/network/graph/binary/artifact-requests/${encodeURIComponent(request.id)}`;
  const projectId = detail.project_id ?? `embed:${path.split("/")[2]}`;
  const publish = () => announce({ projectId, request, scope, statusPath, path, signal });
  publish();
  while (request.status === "queued" || request.status === "running") {
    current(scope, signal);
    await pause(signal);
    current(scope, signal);
    const status = await read<{ artifact_request: NetworkPreparation["request"] }>(
      statusPath,
      { signal },
    );
    request = status.artifact_request;
    publish();
  }
  current(scope, signal);
  if (request.status !== "succeeded") {
    throw new ApiRequestError({
      status: 409,
      message: request.status === "cancelled" ? "Network analysis cancelled" : "Network analysis failed",
    });
  }
  const result = await read<T>(path, { ...init, signal });
  current(scope, signal);
  return result;
}
