import { apiFetch } from "@/api/client";

export type RealtimeMode = "read" | "write";

export type RealtimeAssetKind =
  | "document_workspace"
  | "transform"
  | "spreadsheet_workspace";

export interface RealtimeSessionRead {
  ws_url: string;
  hocuspocus_name: string;
  token: string;
  expires_at: string;
  collab_document_id: string;
  mode: RealtimeMode;
}

export async function createAssetRealtimeSession({
  assetKind,
  assetId,
  docKey,
  mode,
}: {
  assetKind: RealtimeAssetKind;
  assetId: string;
  docKey: string;
  mode: RealtimeMode;
}): Promise<RealtimeSessionRead> {
  return apiFetch<RealtimeSessionRead>("/realtime/sessions", {
    method: "POST",
    body: JSON.stringify({
      asset_kind: assetKind,
      asset_id: assetId,
      doc_key: docKey,
      mode,
    }),
  });
}

export interface RealtimeAuthRetryOptions {
  retryCountRef: { current: number };
  signal: AbortSignal;
  isMounted: () => boolean;
  retry: () => void;
  fail: (message: string) => void;
  reason?: string;
  maxAttempts?: number;
  baseDelayMs?: number;
}

export function scheduleRealtimeAuthRetry({
  retryCountRef,
  signal,
  isMounted,
  retry,
  fail,
  reason,
  maxAttempts = 3,
  baseDelayMs = 500,
}: RealtimeAuthRetryOptions): void {
  retryCountRef.current += 1;
  if (retryCountRef.current <= maxAttempts) {
    const delayMs = retryCountRef.current * baseDelayMs;
    window.setTimeout(() => {
      if (isMounted() && !signal.aborted) retry();
    }, delayMs);
    return;
  }
  fail(reason || "Realtime authentication failed");
}
