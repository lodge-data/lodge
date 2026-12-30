import { useEffect, useMemo, useRef, type RefObject } from "react";
import { useLatest } from "@/hooks/useLatest";
import { defineSourceText } from "@/lib/i18n";
import type {
  AppEmbeddedNetworkHost,
  AppEmbeddedNetworkView,
} from "./appEmbeddedNetwork";
import type { AppNetworkFrameConnection } from "./appNetworkFrameBridge";
import type { AppNetworkPanePicture } from "./appNetworkPanePicture";
import {
  APP_NETWORK_FRAME_CONNECT,
  APP_NETWORK_FRAME_READY,
  type AppNetworkFrameInit,
} from "./appNetworkEmbedProtocol";
import { isEmbeddedRendererWindow } from "./appNetworkEmbedSource";
import type { AppThemeSnapshot } from "./appTheme";

const MAX_EMBEDDED_NETWORKS = 8;
/**
 * Commands wait for the frame's READY handshake, however slowly it loads.
 * This ceiling only catches a frame that never loads: it sits inside the
 * sandboxed app document, so its load errors never reach this window. Two
 * minutes is far beyond a cold dev server, cold CDN or throttled device.
 */
const FRAME_CONNECT_CEILING_MS = 120_000;

/** Commands waiting for one pane's frame to connect, released together. */
interface ConnectionWait {
  promise: Promise<AppNetworkFrameConnection>;
  resolve: (connection: AppNetworkFrameConnection) => void;
  reject: (error: Error) => void;
  ceiling: ReturnType<typeof globalThis.setTimeout>;
}

/**
 * The host side of an app's embedded network panes, shared by the workspace
 * preview and a published app's page.
 *
 * The app's SDK mounts a pane (``host.mount``), the pane's frame announces
 * itself, and this hook answers with a ``MessagePort`` bridged by ``attach``,
 * which decides how the frame's requests reach the API. A frame repeats its
 * announcement until it connects, and a command sent before then waits for
 * it. ``projectId`` is the project the frame believes it reads: the
 * workspace's, or a placeholder a public host's bridge maps onto the
 * publication. ``sessionKey`` names the theme the frames were connected with;
 * a change drops the old connections, and frames that already connected stop
 * announcing, so they do not reconnect. ``retheme`` instead
 * re-themes every connected pane in place, as when a viewer switches light or
 * dark; panes that connect later read ``theme``.
 */
export function useAppEmbeddedNetworks({
  iframeRef,
  projectId,
  sessionKey,
  theme,
  attach,
  entityPages = true,
  pictures = false,
}: {
  iframeRef: RefObject<HTMLIFrameElement | null>;
  projectId: string;
  sessionKey: string;
  theme: () => AppThemeSnapshot;
  attach: (port: MessagePort, embedId: string) => AppNetworkFrameConnection;
  /** Whether the host opens an entity's Lodge page for the frame. */
  entityPages?: boolean;
  /** Whether this host asks panes for pictures of what they show. */
  pictures?: boolean;
}): {
  host: AppEmbeddedNetworkHost;
  views: () => AppEmbeddedNetworkView[];
  /** A picture of one pane, or null while its frame is not connected. */
  picture: (id: string) => Promise<AppNetworkPanePicture | null>;
  retheme: (theme: AppThemeSnapshot) => void;
} {
  const connections = useRef(new Map<string, AppNetworkFrameConnection>());
  const views = useRef(new Map<string, AppEmbeddedNetworkView>());
  const mounted = useRef(new Set<string>());
  const waits = useRef(new Map<string, ConnectionWait>());
  const themeRef = useLatest(theme);
  const attachRef = useLatest(attach);

  const host = useMemo<AppEmbeddedNetworkHost>(() => {
    const waitForConnection = (id: string) => {
      const existing = waits.current.get(id);
      if (existing) return existing.promise;
      const wait = {
        ceiling: globalThis.setTimeout(
          () =>
            endWait(waits.current, id, (pending) =>
              pending.reject(
                new Error(
                  defineSourceText("Embedded network did not become ready."),
                ),
              ),
            ),
          FRAME_CONNECT_CEILING_MS,
        ),
      } as ConnectionWait;
      wait.promise = new Promise((resolve, reject) => {
        wait.resolve = resolve;
        wait.reject = reject;
      });
      waits.current.set(id, wait);
      return wait.promise;
    };

    return {
      mount: (view) => {
        if (
          !mounted.current.has(view.id) &&
          mounted.current.size >= MAX_EMBEDDED_NETWORKS
        ) {
          throw new Error(
            defineSourceText(
              "An app may embed at most {value0} network surfaces.",
              { value0: MAX_EMBEDDED_NETWORKS },
            ),
          );
        }
        mounted.current.add(view.id);
        views.current.set(view.id, view);
      },
      layout: (id, rect) => {
        if (!mounted.current.has(id)) return;
        const view = views.current.get(id);
        if (view) view.rect = rect;
      },
      configure: (id, initialData) => {
        if (!mounted.current.has(id)) {
          throw new Error(defineSourceText("Embedded network is not mounted."));
        }
        const view = views.current.get(id);
        if (view) view.initialData = initialData;
        connections.current.get(id)?.configure(initialData);
      },
      command: async (id, command) => {
        if (!mounted.current.has(id)) {
          throw new Error(defineSourceText("Embedded network is not mounted."));
        }
        const connection =
          connections.current.get(id) ?? (await waitForConnection(id));
        return await connection.command(command);
      },
      unmount: (id) => {
        mounted.current.delete(id);
        views.current.delete(id);
        connections.current.get(id)?.dispose();
        connections.current.delete(id);
        endWait(waits.current, id, (pending) =>
          pending.reject(
            new Error(defineSourceText("Embedded network is not mounted.")),
          ),
        );
      },
    };
  }, []);

  useEffect(() => {
    const active = connections.current;
    const pending = waits.current;
    const onMessage = (event: MessageEvent<unknown>) => {
      const data = event.data as { type?: unknown; id?: unknown } | null;
      if (
        data?.type !== APP_NETWORK_FRAME_READY ||
        typeof data.id !== "string" ||
        !mounted.current.has(data.id) ||
        active.has(data.id) ||
        !isEmbeddedRendererWindow(
          event.source,
          iframeRef.current?.contentWindow,
        )
      ) {
        return;
      }
      const view = views.current.get(data.id);
      if (!view) return;
      const channel = new MessageChannel();
      const connection = attachRef.current(channel.port1, data.id);
      active.set(data.id, connection);
      event.source.postMessage(
        {
          type: APP_NETWORK_FRAME_CONNECT,
          id: data.id,
          initial: {
            projectId,
            hostOrigin: window.location.origin,
            theme: themeRef.current(),
            initialData: view.initialData,
            entityPages,
            pictures,
          } satisfies AppNetworkFrameInit,
        },
        { targetOrigin: "*", transfer: [channel.port2] },
      );
      // Commands the app sent before the frame connected run now, in order.
      endWait(pending, data.id, (wait) => wait.resolve(connection));
    };
    window.addEventListener("message", onMessage);
    return () => {
      window.removeEventListener("message", onMessage);
      for (const connection of active.values()) connection.dispose();
      active.clear();
    };
  }, [attachRef, entityPages, iframeRef, pictures, projectId, sessionKey, themeRef]);

  // A frame keeps announcing itself until it connects, so a waiting command
  // outlives the listener above and ends only when the host itself goes away.
  useEffect(() => {
    const pending = waits.current;
    return () => {
      for (const wait of pending.values()) {
        globalThis.clearTimeout(wait.ceiling);
        wait.reject(
          new Error(defineSourceText("Embedded network frame closed.")),
        );
      }
      pending.clear();
    };
  }, []);

  return useMemo(
    () => ({
      host,
      views: () => [...views.current.values()],
      picture: async (id: string) =>
        (await connections.current.get(id)?.picture()) ?? null,
      retheme: (theme: AppThemeSnapshot) => {
        for (const connection of connections.current.values()) {
          connection.theme(theme);
        }
      },
    }),
    [host],
  );
}

function endWait(
  waits: Map<string, ConnectionWait>,
  id: string,
  settle: (wait: ConnectionWait) => void,
): void {
  const wait = waits.get(id);
  if (!wait) return;
  waits.delete(id);
  globalThis.clearTimeout(wait.ceiling);
  settle(wait);
}
