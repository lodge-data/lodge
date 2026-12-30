import type { EmbeddedNetworkReport } from "./appEmbeddedNetworkReport";
import type { LocalizedText } from "@/lib/i18n";
import type { AppThemeSnapshot } from "./appTheme";

export const APP_PREVIEW_READY = "lodge-app-preview-ready";
export const APP_PREVIEW_CONNECT = "lodge-app-preview-connect";
export const APP_PREVIEW_PROBE = "lodge-app-preview-probe";

export interface AppRpcRequest {
  type: "rpc";
  id: number;
  method: string;
  args: unknown;
}

export interface AppRpcResponse {
  type: "rpc-result";
  id: number;
  result?: unknown;
  /** A result too large to clone, carried as UTF-8 JSON in a transferred
   *  buffer. Set instead of `result`; the frame parses it and resolves the
   *  caller with the same value it would have received inline. */
  resultBuffer?: ArrayBuffer;
  error?: string | AppRpcError;
}

export interface AppRpcError {
  message: string;
  code?: string;
  status?: number;
  details?: unknown;
}

export interface AppPreviewEvent {
  type: "preview-event";
  level: "ready" | "error";
  message: LocalizedText;
}

/** Host-to-app push, scoped to one embedded surface. The only unsolicited
 *  message the app frame accepts besides the one-shot "run": today it carries
 *  a summary-card action link click ({ action, entityId }) so the app can
 *  route to one of its own pages. */
export interface AppEmbedEvent {
  type: "embed-event";
  embedId: string;
  name: string;
  payload: Record<string, unknown>;
}

export interface AppPreviewRenderedElement {
  tag: string;
  classes: string;
  display: string;
  width: number;
  height: number;
  /** False when no author CSS rule matched, i.e. browser-default styling. */
  styled: boolean;
}

/** One thing the agent does in the app it is looking at, before the report. */
export interface AppPreviewStep {
  do: "click" | "type" | "choose" | "press" | "scroll";
  /** Visible text, a field's label or placeholder, or a CSS selector. */
  on: string;
  text?: string;
}

export interface AppPreviewStepResult {
  step: string;
  ok: boolean;
  problem?: string;
}

export interface AppPreviewDiagnostics {
  type: "preview-diagnostics";
  console: Array<{ level: string; text: string }>;
  rendered: {
    element_count: number;
    unstyled_count: number;
    body_text_sample: string;
    elements: AppPreviewRenderedElement[];
    /** Lodge data requests still unanswered when the snapshot was taken. */
    data_requests_pending?: number;
    /** What a person could press or fill in on this screen. */
    controls?: string[];
    images?: { shown: number; failed: number; failed_examples: string[] };
  } | null;
  steps?: AppPreviewStepResult[];
  embeddedNetworks?: EmbeddedNetworkReport[];
  screenshot: string | null;
}

export interface AppPreviewRun {
  type: "run";
  javascript: string;
  css: string;
  theme: AppThemeSnapshot;
  steps?: AppPreviewStep[];
}

/** Re-themes a running app in place, as when its viewer switches light/dark. */
export interface AppPreviewThemeUpdate {
  type: "theme";
  theme: AppThemeSnapshot;
}
