import { useContextualConnection } from "@/modules/admin/connectors/useContextualConnection";
import { useEffect, useRef, useState } from "react";
import { entityPagePath } from "@/modules/network-analysis/entityDetailPaths";
import { useLatest } from "@/hooks/useLatest";
import {
  attachAppNetworkFrameBridge,
  workspaceFrameFetch,
} from "./appNetworkFrameBridge";
import { useAppEmbeddedNetworks } from "./useAppEmbeddedNetworks";
import type { AppPreviewDiagnostics } from "./appPreviewProtocol";
import { attachAppPreviewSession } from "./appPreviewSession";
import type { AppRuntimeContext } from "./appRuntimeContext";
import type { AppCompileResult } from "./types";
import { captureAppTheme } from "./appTheme";
import { useI18n } from "@/lib/i18n";
import { APP_FRAME_PERMISSIONS, APP_FRAME_SANDBOX } from "./appFrameSandbox";
import { ApprovalsToolbarButton } from "@/modules/approvals/ApprovalsToolbarButton";
import { useValueMenu } from "@/modules/lineage/valueSource/valueMenuContext";

export function AppPreview({
  appName,
  projectId,
  workspaceId,
  revision,
  colorScheme,
  tone,
  result,
  onError,
  onReady,
  onDiagnostics,
  onContext,
}: {
  appName: string;
  projectId: string;
  workspaceId: string;
  revision: number;
  colorScheme: "light" | "dark";
  tone: "neutral" | "warm";
  result: AppCompileResult;
  onError: (message: string) => void;
  onReady: () => void;
  onDiagnostics?: (
    revision: number,
    diagnostics: AppPreviewDiagnostics,
  ) => void;
  onContext?: (context: AppRuntimeContext) => void;
}) {
  const { t: i18nT } = useI18n();
  const connection = useContextualConnection(projectId);
  const connectionRef = useLatest(connection.prompt);
  const iframeRef = useRef<HTMLIFrameElement | null>(null);
  const [nonce] = useState(() => crypto.randomUUID());
  const [approvalRequest, setApprovalRequest] = useState<{
    runId: string;
    sequence: number;
  } | null>(null);
  // The bridge's host-to-app push, present only while a session is connected.
  // Embed frames raise card-link events through their own port; this relays
  // them onto the app data-bridge port for the app's onCardLink callback.
  const embedEventSenderRef = useRef<
    | ((
        embedId: string,
        name: string,
        payload: Record<string, unknown>,
      ) => void)
    | null
  >(null);
  // A right-clicked tagged value in the app frame, or a node in a network
  // pane nested in it, opens Lodge's source menu over the preview.
  const openValueMenuRef = useLatest(useValueMenu());
  const embeddedNetworks = useAppEmbeddedNetworks({
    iframeRef,
    projectId,
    sessionKey: `${colorScheme}:${tone}`,
    theme: () => captureAppTheme(colorScheme),
    attach: (port, embedId) =>
      attachAppNetworkFrameBridge(port, workspaceFrameFetch(projectId, workspaceId), {
        onCardLink: (action, entityId) =>
          embedEventSenderRef.current?.(embedId, "card-link", {
            action,
            entityId,
          }),
        // The frame cannot open a tab (sandboxed without popups); the host
        // opens the entity's page in this shell for it.
        onOpenEntity: (entityId) =>
          window.open(
            entityPagePath(projectId, entityId),
            "_blank",
            "noopener,noreferrer",
          ),
        onPaneState: (state) =>
          embedEventSenderRef.current?.(
            embedId,
            "pane-state",
            state as unknown as Record<string, unknown>,
          ),
      }),
  });
  const embeddedNetworkHost = embeddedNetworks.host;
  // Preview callbacks close over changing parent state. Keep every callback
  // current without treating it as session identity: the iframe posts READY
  // exactly once, so re-attaching after a parent render cannot reconnect the
  // MessageChannel and leaves SDK requests waiting until they time out.
  const errorRef = useLatest(onError);
  const readyRef = useLatest(onReady);
  const diagnosticsRef = useLatest(onDiagnostics);
  const contextRef = useLatest(onContext);

  useEffect(() => {
    const iframe = iframeRef.current;
    if (!iframe) return;
    const detach = attachAppPreviewSession({
      iframe,
      nonce,
      projectId,
      workspaceId,
      result,
      theme: () => captureAppTheme(colorScheme),
      onEvent: (event) => {
        if (event.level === "error") errorRef.current(i18nT(event.message));
        else readyRef.current();
      },
      onDiagnostics: (diagnostics) =>
        diagnosticsRef.current?.(revision, {
          ...diagnostics,
          embeddedNetworks: embeddedNetworks.views().map((view) => ({
            id: view.id,
            rect: view.rect,
            workspaceId:
              typeof view.initialData.workspace_id === "string"
                ? view.initialData.workspace_id
                : null,
            graphCount: Array.isArray(view.initialData.graphs)
              ? view.initialData.graphs.length
              : 0,
            views: Array.isArray(view.initialData.graphs)
              ? view.initialData.graphs
                  .map((graph) =>
                    graph && typeof graph === "object"
                      ? (graph as Record<string, unknown>).view
                      : null,
                  )
                  .filter((view): view is string => typeof view === "string")
              : [],
          })),
        }),
      onContext: (context) => contextRef.current?.(context),
      onOperationApprovalRequired: (runId) =>
        setApprovalRequest((request) => ({
          runId,
          sequence: (request?.sequence ?? 0) + 1,
        })),
      onConnectionRequired: (requirement, signal) =>
        connectionRef.current(requirement, signal),
      embeddedNetworkHost,
      registerEmbedEventSender: (send) => {
        embedEventSenderRef.current = send;
      },
      onValueMenu: (request) =>
        openValueMenuRef.current?.(request, { projectId }),
    });
    return () => {
      embedEventSenderRef.current = null;
      detach();
    };
    // The refs are stable and intentionally stand in for callback props. A
    // source revision, build result, project, theme, or nonce starts a new
    // session; a parent render does not.
  }, [
    nonce,
    projectId,
    workspaceId,
    revision,
    result,
    colorScheme,
    tone,
    errorRef,
    readyRef,
    diagnosticsRef,
    contextRef,
    connectionRef,
    openValueMenuRef,
    embeddedNetworkHost,
    embeddedNetworks,
    i18nT,
  ]);

  return (
    <div className="relative h-full w-full overflow-hidden bg-background">
      <iframe
        ref={iframeRef}
        src={`/app-preview-host.html#${encodeURIComponent(nonce)}`}
        title={i18nT("{value0} preview", { value0: appName })}
        sandbox={APP_FRAME_SANDBOX}
        allow={APP_FRAME_PERMISSIONS}
        className="h-full w-full border-0 bg-background"
      />
      {/* No standing approvals button over the app: apps present approvals
          themselves through the SDK. The dialog opens only for a run an app
          created without taking its approval ({ approval: "app" }). */}
      {connection.dialog}
      <ApprovalsToolbarButton
        projectId={projectId}
        openRequest={approvalRequest?.sequence ?? 0}
        requestedRunId={approvalRequest?.runId}
        hideTrigger
      />
    </div>
  );
}
