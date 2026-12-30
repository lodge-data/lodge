import { useContextualConnection } from "@/modules/admin/connectors/useContextualConnection";
import { useEffect, useRef, useState } from "react";
import { entityPagePath } from "@/modules/network-analysis/entityDetailPaths";
import { useLatest } from "@/hooks/useLatest";
import {
  attachAppNetworkFrameBridge,
  workspaceFrameFetch,
} from "./appNetworkFrameBridge";
import { reportEmbeddedNetworks } from "./appEmbeddedNetworkReport";
import type { EmbeddedNetworkPaneState } from "./appEmbeddedNetworkState";
import { useAppEmbeddedNetworks } from "./useAppEmbeddedNetworks";
import type { AppPreviewDiagnostics, AppPreviewStep } from "./appPreviewProtocol";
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
  steps,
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
  steps?: AppPreviewStep[];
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
  // What each embedded pane last said it shows, for the agent's report.
  const paneStatesRef = useRef(new Map<string, EmbeddedNetworkPaneState>());
  const embeddedNetworks = useAppEmbeddedNetworks({
    pictures: true,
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
        onPaneState: (state) => {
          paneStatesRef.current.set(embedId, state);
          embedEventSenderRef.current?.(
            embedId,
            "pane-state",
            state as unknown as Record<string, unknown>,
          );
        },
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
  const stepsRef = useLatest(steps);

  useEffect(() => {
    const iframe = iframeRef.current;
    if (!iframe) return;
    let detached = false;
    const detach = attachAppPreviewSession({
      iframe,
      nonce,
      projectId,
      workspaceId,
      result,
      steps: stepsRef.current,
      theme: () => captureAppTheme(colorScheme),
      onEvent: (event) => {
        if (event.level === "error") errorRef.current(i18nT(event.message));
        else readyRef.current();
      },
      onDiagnostics: (diagnostics) =>
        void reportEmbeddedNetworks(
          embeddedNetworks.views(),
          (id) => paneStatesRef.current.get(id),
          embeddedNetworks.picture,
        ).then((networks) => {
          // A newer run owns the report by now.
          if (detached) return;
          diagnosticsRef.current?.(revision, {
            ...diagnostics,
            embeddedNetworks: networks,
          });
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
      detached = true;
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
    stepsRef,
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
