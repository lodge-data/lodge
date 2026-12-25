const DEFAULT_REALTIME_STARTUP_TIMEOUT_MS = 8000;

interface StartupTimeoutOptions {
  wsUrl: string;
  signal: AbortSignal;
  onTimeout: (message: string) => void;
  timeoutMs?: number;
}

export function scheduleRealtimeStartupTimeout({
  wsUrl,
  signal,
  onTimeout,
  timeoutMs = DEFAULT_REALTIME_STARTUP_TIMEOUT_MS,
}: StartupTimeoutOptions): () => void {
  if (signal.aborted) return () => {};
  let cleared = false;
  const clear = () => {
    if (cleared) return;
    cleared = true;
    window.clearTimeout(timer);
    signal.removeEventListener("abort", clear);
  };
  const timer = window.setTimeout(() => {
    clear();
    if (!signal.aborted) onTimeout(realtimeStartupDiagnostic(wsUrl));
  }, timeoutMs);
  signal.addEventListener("abort", clear, { once: true });
  return clear;
}

export function realtimeStartupDiagnostic(wsUrl: string): string {
  const parsed = parseUrl(wsUrl);
  if (!parsed) {
    return "Realtime could not connect because the collaboration endpoint is not a valid WebSocket URL.";
  }

  const currentProtocol =
    typeof window === "undefined" ? "" : window.location.protocol;
  if (currentProtocol === "https:" && parsed.protocol === "ws:") {
    return "Realtime is blocked because this HTTPS page received a plain ws:// collaboration URL. Set LODGE_REALTIME_HOCUSPOCUS_WS_URL to wss://<your-domain>/realtime-collab and keep connect-src allowing wss:.";
  }

  const endpoint = `${parsed.protocol}//${parsed.host}${parsed.pathname}`;
  if (parsed.protocol === "wss:") {
    return `Realtime could not connect to ${endpoint}. Check that /realtime-collab is proxied with WebSocket upgrade headers and that CSP connect-src allows wss:.`;
  }

  return `Realtime could not connect to ${endpoint}. For local development, make sure the Hocuspocus sidecar is running; for production, use wss://<your-domain>/realtime-collab.`;
}

function parseUrl(value: string): URL | null {
  try {
    return new URL(value);
  } catch {
    return null;
  }
}
