import type { RequestConnection } from "@/modules/admin/connectors/contextualConnection";
import { apiReadScope } from "@/api/readScope";
import { reportAppTimings } from "./api";
import { attachAppDataBridge, type AppRpcTarget } from "./appDataBridge";
import { sharedWorkspaceReadCache } from "./appRpcReadCache";
import { dialogNoticesBootstrap } from "./appFrameDialogs";
import { AppTimingAggregator } from "./appTimingAggregator";
import { startAppTimingReporter } from "./appTimingReporter";
import type { AppEmbeddedNetworkHost } from "./appEmbeddedNetwork";
import type {
  AppPreviewDiagnostics,
  AppPreviewRun,
  AppPreviewStep,
  AppPreviewThemeUpdate,
} from "./appPreviewProtocol";
import type { AppRuntimeContext } from "./appRuntimeContext";
import {
  APP_PREVIEW_CONNECT,
  APP_PREVIEW_PROBE,
  APP_PREVIEW_READY,
} from "./appPreviewProtocol";
import type { AppThemeSnapshot } from "./appTheme";
import { defineText } from "@/lib/i18n";
import type { ValueMenuRequest } from "@/modules/lineage/valueSource/valueMenuRequest";
import type { AppRpcRequest } from "./appPreviewProtocol";
import type { LocalizedText } from "@/lib/i18n";
import {
  APP_EXTERNAL_LINK,
  externalLinksBootstrap,
  openAppExternalLink,
} from "./appExternalLinks";

export interface AppPreviewSessionHostOptions {
  iframe: HTMLIFrameElement;
  nonce: string;
  result: { javascript: string; css: string };
  theme: () => AppThemeSnapshot;
  onEvent: (event: {
    level: "ready" | "error";
    message: LocalizedText;
  }) => void;
  onDiagnostics?: (diagnostics: AppPreviewDiagnostics) => void;
  onContext?: (context: AppRuntimeContext) => void;
  workspaceId?: string;
  onOperationApprovalRequired?: (runId: string) => void;
  onConnectionRequired?: RequestConnection;
  embeddedNetworkHost?: AppEmbeddedNetworkHost;
  /** Receives the bridge's embed-event sender once the session connects; see
   *  AppDataBridgeOptions.registerEmbedEventSender. */
  registerEmbedEventSender?: (
    send: (
      embedId: string,
      name: string,
      payload: Record<string, unknown>,
    ) => void,
  ) => void;
  /** Receives, once the session connects, the push that re-themes the running
   *  app without restarting it. It is a no-op after the session detaches. */
  registerThemeSender?: (send: (theme: AppThemeSnapshot) => void) => void;
  /** Receives a right-clicked tagged value, its point moved into this
   *  document's viewport. */
  onValueMenu?: (request: ValueMenuRequest) => void;
  cacheRead?: (request: AppRpcRequest) => boolean;
  /** What the agent does in the app before it is inspected. Nothing the app
   *  sends while they run may change data: the agent is looking, not acting. */
  steps?: AppPreviewStep[];
}

/** A preview of a project's app (``projectId``), or a host's own requests
 *  (``dispatch``: a published app's public reads). */
export type AppPreviewSessionOptions = AppPreviewSessionHostOptions &
  AppRpcTarget;

export function attachAppPreviewSession(
  options: AppPreviewSessionOptions,
): () => void {
  const {
    iframe,
    nonce,
    result,
    theme,
    onEvent,
    onDiagnostics,
    onContext,
    workspaceId,
    onOperationApprovalRequired,
    onConnectionRequired,
    embeddedNetworkHost,
    registerEmbedEventSender,
    registerThemeSender,
    onValueMenu,
  } = options;
  const target: AppRpcTarget =
    options.dispatch !== undefined
      ? { dispatch: options.dispatch }
      : { projectId: options.projectId };
  let disposeBridge: (() => void) | null = null;
  let stopTiming: (() => void) | null = null;
  let connected = false;
  let detached = false;
  const timeout = window.setTimeout(() => {
    if (!connected) {
      onEvent({
        level: "error",
        message: defineText(
          "Preview host did not start. Check its CSP and response headers.",
        ),
      });
    }
  }, 10_000);
  const onMessage = (event: MessageEvent<unknown>) => {
    if (event.source !== iframe.contentWindow) return;
    const data = event.data as {
      type?: unknown;
      nonce?: unknown;
      href?: unknown;
    } | null;
    if (connected && data?.type === APP_EXTERNAL_LINK && data.nonce === nonce) {
      openAppExternalLink(data.href);
      return;
    }
    if (connected) return;
    if (data?.type !== APP_PREVIEW_READY || data.nonce !== nonce) return;
    connected = true;
    window.clearTimeout(timeout);
    const channel = new MessageChannel();
    const timing = workspaceId ? new AppTimingAggregator() : undefined;
    if (timing && workspaceId) {
      stopTiming = startAppTimingReporter({
        aggregator: timing,
        send: (report) => reportAppTimings(workspaceId, report),
        onError: (error) => console.warn("App timing report dropped", error),
      });
    }
    const readCache =
      options.dispatch === undefined && workspaceId
        ? sharedWorkspaceReadCache(
            `${options.projectId}:${workspaceId}`,
            apiReadScope,
          )
        : undefined;
    disposeBridge = attachAppDataBridge({
      ...target,
      port: channel.port1,
      onEvent,
      onDiagnostics,
      onContext,
      workspaceId,
      onOperationApprovalRequired,
      onConnectionRequired,
      embeddedNetworkHost,
      registerEmbedEventSender,
      timing,
      cacheRead: options.cacheRead,
      readOnly: Boolean(options.steps?.length),
      ...(readCache ? { readCache } : {}),
      onValueMenu: onValueMenu
        ? (request) => {
            const box = iframe.getBoundingClientRect();
            onValueMenu({
              ...request,
              x: request.x + box.left,
              y: request.y + box.top,
            });
          }
        : undefined,
    });
    iframe.contentWindow?.postMessage(
      { type: APP_PREVIEW_CONNECT, nonce },
      "*",
      [channel.port2],
    );
    channel.port1.postMessage({
      type: "run",
      javascript:
        externalLinksBootstrap(nonce) +
        dialogNoticesBootstrap() +
        result.javascript,
      css: result.css,
      theme: theme(),
      steps: options.steps ?? [],
    } satisfies AppPreviewRun);
    registerThemeSender?.((next) => {
      if (detached) return;
      channel.port1.postMessage({
        type: "theme",
        theme: next,
      } satisfies AppPreviewThemeUpdate);
    });
  };
  window.addEventListener("message", onMessage);
  iframe.contentWindow?.postMessage({ type: APP_PREVIEW_PROBE, nonce }, "*");
  return () => {
    detached = true;
    window.clearTimeout(timeout);
    window.removeEventListener("message", onMessage);
    // The bridge first, so requests still waiting on the frame are counted
    // before the final report goes out.
    disposeBridge?.();
    stopTiming?.();
  };
}
