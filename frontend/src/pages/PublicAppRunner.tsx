/**
 * The running app of a published page: the sandboxed frame, its data bridge
 * (every read and write goes through the publication with the viewer's app
 * credential), the human review of operations, and the value menu, which also
 * reads with that credential so it shows only what the viewer may see.
 */

import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useLatest } from "@/hooks/useLatest";
import { useI18n } from "@/lib/i18n";
import { attachAppNetworkFrameBridge } from "@/modules/app-workspace/appNetworkFrameBridge";
import { attachAppPreviewSession } from "@/modules/app-workspace/appPreviewSession";
import { APP_FRAME_PERMISSIONS, APP_FRAME_SANDBOX } from "@/modules/app-workspace/appFrameSandbox";
import {
  captureAppTheme,
  pinnedAppTheme,
  type AppThemeSnapshot,
} from "@/modules/app-workspace/appTheme";
import {
  createPublicAppDispatcher,
  createPublicAppTransport,
  PUBLIC_EMBED_PROJECT,
  publicAppVisitorId,
  publicFrameFetch,
  type PublicAppCredentials,
  type PublicAppOperationCredentials,
  type PublicAppViewing,
} from "@/modules/app-workspace/publicAppBridge";
import type { PublicAppReviewSelection } from "@/modules/app-workspace/PublicAppOperationReview";
import { readPublicReview } from "@/modules/app-workspace/publicAppReviewRequest";
import { useAppEmbeddedNetworks } from "@/modules/app-workspace/useAppEmbeddedNetworks";
import { ValueMenuContext } from "@/modules/lineage/valueSource/valueMenuContext";
import { useValueMenuState } from "@/modules/lineage/valueSource/useValueMenuState";
import type { Appearance } from "./publicAppAppearance";
import { publicViewAsHeaders, type PublicViewAs } from "./publicAppViewAs";
import type { PublicAppManifest } from "./publicAppSession";

const LazyOperationReview = lazy(() => import("@/modules/app-workspace/PublicAppOperationReview")
  .then((module) => ({ default: module.PublicAppOperationReview })));
// Loaded on the first click of a tagged value, not with every page.
const LazyValueSourceMenu = lazy(() => import("@/modules/app-workspace/PublicValueSourceMenu")
  .then((module) => ({ default: module.PublicValueSourceMenu })));

export function PublicAppRunner({
  token,
  manifest,
  javascript,
  credentials,
  operationCredentials,
  viewAs,
  mode,
}: {
  token: string;
  manifest: PublicAppManifest;
  /** The mode the page shows: the viewer's choice, or the pinned one. */
  mode: Appearance;
  javascript: string;
  credentials: PublicAppCredentials | undefined;
  operationCredentials: PublicAppOperationCredentials;
  viewAs: PublicViewAs | null;
}) {
  const { t: i18nT } = useI18n();
  // The frame announces itself once; a session re-attached for a new
  // translator could never reconnect, so the translator is read through a ref.
  const translate = useLatest(i18nT);
  const iframeRef = useRef<HTMLIFrameElement | null>(null);
  const [nonce] = useState(() => crypto.randomUUID());
  const [error, setError] = useState<string | null>(null);
  const [visitorId] = useState(publicAppVisitorId);
  const [review, setReview] = useState<PublicAppReviewSelection | null>(() => {
    const runId = readPublicReview(token);
    return runId ? { runId, sequence: 1 } : null;
  });
  const requestSignIn = useCallback(() => {
    setReview((current) => current ?? { runId: null, sequence: 1 });
  }, []);
  const requestReview = useCallback((runId: string) => {
    // App code cannot replace a human's active review/confirmation.
    setReview((current) => current ?? { runId, sequence: 1 });
  }, []);
  const viewing = useMemo<PublicAppViewing | null>(
    () =>
      viewAs && {
        headers: publicViewAsHeaders(viewAs),
        readOnlyMessage: i18nT(
          "You are viewing as {label}, so you cannot change anything.",
          { label: viewAs.label },
        ),
      },
    [viewAs, i18nT],
  );
  const transport = useMemo(
    () =>
      createPublicAppTransport({
        token,
        routes: manifest.routes,
        visitorId,
        credentials,
        operationRoutes: manifest.operation_routes,
        operationCredentials,
        onSignInRequired: requestSignIn,
        onOperationApprovalRequired: requestReview,
        viewing,
      }),
    [credentials, manifest.routes, manifest.operation_routes, operationCredentials, requestSignIn, requestReview, token, visitorId, viewing],
  );
  // What the frame and its panes render with: the pinned snapshot, or Lodge's
  // own palette for the viewer's mode, read off this page (which carries no
  // tenant branding) once it shows that mode.
  const pinned = pinnedAppTheme(manifest.theme);
  const currentTheme = useCallback(
    () => pinned ?? captureAppTheme(mode),
    [mode, pinned],
  );
  const themeRef = useLatest(currentTheme);
  const themeSenderRef = useRef<((theme: AppThemeSnapshot) => void) | null>(
    null,
  );
  // The app's own push channel to its embedded panes, live while connected.
  const embedEventSenderRef = useRef<
    ((embedId: string, name: string, payload: Record<string, unknown>) => void) | null
  >(null);
  // The value menu reads through the publication with this viewer's app
  // credential: a guest has no Lodge session, and a member's Lodge session
  // is not scoped to the app's tenant on this host.
  const valueMenu = useValueMenuState();
  const embeddedNetworks = useAppEmbeddedNetworks({
    iframeRef,
    // The frame names a project in every path it requests; the public bridge
    // drops it, since the publication decides the project.
    projectId: PUBLIC_EMBED_PROJECT,
    sessionKey: token,
    theme: () => themeRef.current(),
    entityPages: false,
    attach: (port, embedId) =>
      attachAppNetworkFrameBridge(port, publicFrameFetch(transport), {
        onCardLink: (action, entityId) =>
          embedEventSenderRef.current?.(embedId, "card-link", { action, entityId }),
        onPaneState: (state) =>
          embedEventSenderRef.current?.(
            embedId,
            "pane-state",
            state as unknown as Record<string, unknown>,
          ),
      }),
  });

  useEffect(() => {
    const iframe = iframeRef.current;
    if (!iframe) return;
    const dispatch = createPublicAppDispatcher({
      token,
      routes: manifest.routes,
      visitorId,
      credentials,
      operationRoutes: manifest.operation_routes,
      operationCredentials,
      onSignInRequired: requestSignIn,
      onOperationApprovalRequired: requestReview,
      networkHost: embeddedNetworks.host,
      viewing,
    });
    const detach = attachAppPreviewSession({
      iframe,
      nonce,
      dispatch,
      result: { javascript, css: manifest.css },
      theme: () => themeRef.current(),
      onEvent: (event) => {
        if (event.level === "error") setError(translate.current(event.message));
      },
      registerEmbedEventSender: (send) => {
        embedEventSenderRef.current = send;
      },
      registerThemeSender: (send) => {
        themeSenderRef.current = send;
      },
      onValueMenu: valueMenu.open,
      cacheRead: (request) => {
        if (request.method !== "api" || !request.args || typeof request.args !== "object") return true;
        const { method = "GET", path } = request.args as { method?: string; path?: string };
        return typeof method === "string" && typeof path === "string" &&
          !transport.operationRoutes.resolve(method, path);
      },
    });
    return () => {
      embedEventSenderRef.current = null;
      themeSenderRef.current = null;
      detach();
    };
  }, [
    credentials,
    embeddedNetworks,
    javascript,
    manifest,
    nonce,
    valueMenu.open,
    themeRef,
    token,
    translate,
    visitorId,
    operationCredentials,
    requestSignIn,
    requestReview,
    transport,
    viewing,
  ]);

  // Re-theme the running app and its panes in place when the mode changes.
  // A passive effect: the page provider has already put the mode on the
  // document, so the captured palette is the new mode's.
  // Before the frame connects there is nobody to tell; it reads the theme then.
  useEffect(() => {
    const send = themeSenderRef.current;
    if (!send) return;
    const theme = currentTheme();
    send(theme);
    embeddedNetworks.retheme(theme);
  }, [currentTheme, embeddedNetworks]);

  return (
    <ValueMenuContext.Provider value={valueMenu.open}>
    <div className="relative h-full w-full overflow-hidden bg-background">
      <iframe
        ref={iframeRef}
        src={`/app-preview-host.html#${encodeURIComponent(nonce)}`}
        title={manifest.name}
        sandbox={APP_FRAME_SANDBOX}
        allow={APP_FRAME_PERMISSIONS}
        className="h-full w-full border-0 bg-background"
      />
      {review ? <Suspense fallback={null}><LazyOperationReview publication={token}
        selection={review} transport={transport} onClose={() => setReview(null)} /></Suspense> : null}
      {valueMenu.opened ? (
        <Suspense fallback={null}>
          <LazyValueSourceMenu
            key={valueMenu.opened.key}
            request={valueMenu.opened.request}
            transport={transport}
            onClose={valueMenu.close}
          />
        </Suspense>
      ) : null}
      {error ? (
        <div
          role="alert"
          className="absolute inset-x-2 bottom-12 border border-destructive/40 bg-background/95 px-3 py-2 text-xs text-destructive shadow-sm"
        >
          {error}
        </div>
      ) : null}
    </div>
    </ValueMenuContext.Provider>
  );
}
