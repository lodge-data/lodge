import {
  StrictMode,
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { createRoot } from "react-dom/client";
import { MemoryRouter } from "react-router-dom";
import {
  apiFetch,
  setApiFetchTransport,
  type ApiFetchTransport,
} from "@/api/client";
import type { User } from "@/api/types";
import { ScopedActiveProjectProvider } from "@/hooks/useActiveProject";
import { ConfirmProvider } from "@/providers/ConfirmProvider";
import { I18nProvider } from "@/providers/I18nProvider";
import { ScopedAuthProvider } from "@/providers/AuthProvider";
import { ScopedThemeProvider } from "@/providers/ThemeProvider";
import { AppEmbeddedNetworkPane } from "@/modules/app-workspace/AppEmbeddedNetworkPane";
import { EmbeddedProjectBranchProvider } from "@/modules/app-workspace/EmbeddedProjectBranchProvider";
import { installEmbeddedBasemapProtocol } from "@/modules/network-analysis/geo/geoMapProtocol";
import type { EmbeddedNetworkCommand } from "@/modules/app-workspace/appEmbeddedNetwork";
import type { EmbeddedNetworkPaneState } from "@/modules/app-workspace/appEmbeddedNetworkState";
import {
  embeddedNetworkTheme,
  readFrameTheme,
} from "@/modules/app-workspace/appEmbeddedNetworkPaneConfig";
import {
  APP_THEME_TOKEN_NAMES,
  type AppThemeSnapshot,
} from "@/modules/app-workspace/appTheme";
import {
  keepDrawingsReadable,
  pictureOfPane,
} from "@/modules/app-workspace/appNetworkPanePicture";
import {
  attachAppNetworkFrameControlQueue,
  type AppNetworkFrameControlRequest,
} from "@/modules/app-workspace/appNetworkFrameControlQueue";
import {
  APP_NETWORK_FRAME_CONNECT,
  APP_NETWORK_FRAME_READY,
  serializeRequestInit,
  type AppNetworkFrameInit,
  type AppNetworkFrameRequest,
  type AppNetworkFrameResponse,
} from "@/modules/app-workspace/appNetworkEmbedProtocol";
import "./index.css";
import { defineSourceText, defineText, sourceText } from "@/lib/i18n";
import {
  ValueMenuContext,
  type OpenValueMenu,
} from "@/modules/lineage/valueSource/valueMenuContext";


const embedId = decodeURIComponent(window.location.hash.slice(1));
if (!/^[a-zA-Z0-9:_-]{1,128}$/.test(embedId)) {
  throw new Error(sourceText(defineText("Invalid embedded network id.")));
}

function requireRootElement(): HTMLElement {
  const element = document.getElementById("root");
  if (!element) throw new Error(defineSourceText("Embedded network root is missing."));
  return element;
}

const rootElement = requireRootElement();

function showStartupStatus(message: string, error = false): void {
  rootElement.textContent = message;
  rootElement.style.color = error ? "#fca5a5" : "#a3a3a3";
}

showStartupStatus("Connecting Lodge network…");
const connectionTimeout = window.setTimeout(
  () => showStartupStatus("Lodge network connection timed out.", true),
  5_000,
);

function transportFor(port: MessagePort): ApiFetchTransport {
  let nextRequestId = 1;
  const pending = new Map<
    number,
    {
      resolve: (response: Response) => void;
      reject: (error: Error) => void;
      cleanup: () => void;
    }
  >();
  const streams = new Map<
    number,
    {
      controller: ReadableStreamDefaultController<Uint8Array>;
      cleanup: () => void;
    }
  >();
  port.addEventListener(
    "message",
    (event: MessageEvent<AppNetworkFrameResponse>) => {
      const message = event.data;
      if (message.type === "fetch-stream-chunk") {
        const stream = streams.get(message.requestId);
        if (!stream) return;
        if (message.error) {
          streams.delete(message.requestId);
          stream.cleanup();
          stream.controller.error(new Error(message.error));
        } else if (message.done) {
          streams.delete(message.requestId);
          stream.cleanup();
          stream.controller.close();
        } else if (message.body) {
          stream.controller.enqueue(new Uint8Array(message.body));
        }
        return;
      }
      if (
        message.type !== "fetch-result" &&
        message.type !== "fetch-stream-start" &&
        message.type !== "request-result"
      ) {
        return;
      }
      const waiter = pending.get(message.requestId);
      if (!waiter) return;
      pending.delete(message.requestId);
      if (message.type === "request-result") {
        waiter.cleanup();
        waiter.reject(
          new Error(
            message.error ??
              defineSourceText("Embedded network request failed."),
          ),
        );
        return;
      }
      if (message.type === "fetch-stream-start") {
        const body = new ReadableStream<Uint8Array>({
          start(controller) {
            streams.set(message.requestId, {
              controller,
              cleanup: waiter.cleanup,
            });
          },
        });
        waiter.resolve(
          new Response(body, {
            status: message.status,
            statusText: message.statusText,
            headers: message.headers,
          }),
        );
        return;
      }
      waiter.cleanup();
      waiter.resolve(
        new Response(message.body, {
          status: message.status,
          statusText: message.statusText,
          headers: message.headers,
        }),
      );
    },
  );
  // MessagePorts using addEventListener do not dispatch until explicitly
  // started. Without this, requests reach the parent but every response waits
  // forever in WebKit.
  port.start();
  return (path, init) =>
    new Promise<Response>((resolve, reject) => {
      const requestId = nextRequestId++;
      const abort = () => {
        const waiter = pending.get(requestId);
        const stream = streams.get(requestId);
        if (!waiter && !stream) return;
        if (waiter) {
          pending.delete(requestId);
          waiter.cleanup();
        }
        if (stream) {
          streams.delete(requestId);
          stream.cleanup();
          stream.controller.error(
            new DOMException("The operation was aborted.", "AbortError"),
          );
        }
        port.postMessage({
          type: "cancel-fetch",
          requestId,
        } satisfies AppNetworkFrameRequest);
        if (waiter) {
          reject(new DOMException("The operation was aborted.", "AbortError"));
        }
      };
      const cleanup = () => init.signal?.removeEventListener("abort", abort);
      if (init.signal?.aborted) {
        reject(new DOMException("The operation was aborted.", "AbortError"));
        return;
      }
      let serialized;
      try {
        serialized = serializeRequestInit(init);
      } catch (error) {
        reject(error instanceof Error ? error : new Error(String(error)));
        return;
      }
      pending.set(requestId, { resolve, reject, cleanup });
      init.signal?.addEventListener("abort", abort, { once: true });
      port.postMessage({
        type: "fetch",
        requestId,
        path,
        init: serialized,
      } satisfies AppNetworkFrameRequest);
    });
}

function installNativeFetchBridge(
  transport: ApiFetchTransport,
  hostOrigin: string,
): void {
  const origin = new URL(hostOrigin).origin;
  const nativeFetch = globalThis.fetch.bind(globalThis);
  (
    globalThis as typeof globalThis & { __LODGE_EMBED_HOST_ORIGIN__?: string }
  ).__LODGE_EMBED_HOST_ORIGIN__ = origin;
  globalThis.fetch = (input: RequestInfo | URL, init?: RequestInit) => {
    const requestUrl = input instanceof Request ? input.url : String(input);
    const url = new URL(requestUrl, origin);
    if (url.origin === origin && url.pathname.startsWith("/api/")) {
      return transport(`${url.pathname.slice(4)}${url.search}`, {
        ...(input instanceof Request
          ? {
              method: input.method,
              headers: input.headers,
              body: input.body,
              signal: input.signal,
            }
          : {}),
        ...init,
      });
    }
    return nativeFetch(input, init);
  };
}

function applyTheme(theme: AppThemeSnapshot): void {
  const root = document.documentElement;
  root.classList.toggle("dark", theme.mode === "dark");
  root.classList.toggle("light", theme.mode === "light");
  root.dataset.tone = theme.tone;
  // A new theme replaces the last one's inlined tokens rather than layering
  // over them; a theme without tokens falls back to this frame's stylesheet.
  for (const name of APP_THEME_TOKEN_NAMES) root.style.removeProperty(name);
  for (const [name, value] of Object.entries(theme.tokens)) {
    root.style.setProperty(name, value);
  }
}

export function EmbeddedNetworkRoot({
  port,
  subscribeToControls,
  initial,
  user,
}: {
  port: MessagePort;
  subscribeToControls: (
    listener: (request: AppNetworkFrameControlRequest) => void,
  ) => () => void;
  initial: AppNetworkFrameInit;
  user: User | null;
}) {
  const [initialData, setInitialData] = useState(initial.initialData);
  const [hostTheme, setHostTheme] = useState(initial.theme);
  const theme = useMemo(
    () => embeddedNetworkTheme(hostTheme, initialData),
    [hostTheme, initialData],
  );
  useLayoutEffect(() => applyTheme(theme), [theme]);
  const [revision, setRevision] = useState(0);
  const commandRef = useRef<EmbeddedNetworkCommand | null>(null);
  // Summary-card action links travel frame-to-host as an unsolicited event;
  // the host relays them to the app's onCardLink callback.
  const handleCardLink = useCallback(
    (action: string, entityId: string) =>
      port.postMessage({
        type: "card-link",
        action,
        entityId,
      } satisfies AppNetworkFrameResponse),
    [port],
  );
  // "Where this came from" on a node or map mark. The host owns the menu,
  // but only the app frame around this one knows where this frame sits, so
  // the request goes to it with the point in this frame's coordinates; it
  // adds its offset and forwards the request over its own host bridge.
  const openValueMenu = useCallback<OpenValueMenu>(
    (request) => window.parent.postMessage({ type: "lodge-network-value-menu", ...request }, "*"),
    [],
  );
  const handleOpenEntityPage = useCallback(
    (entityId: string) =>
      port.postMessage({ type: "open-entity", entityId } satisfies AppNetworkFrameResponse),
    [port],
  );

  // What the map is showing, on every change. The host relays it to the
  // app's onStateChange callback, which is how a panel beside the map knows
  // what to chart.
  const handlePaneState = useCallback(
    (state: EmbeddedNetworkPaneState) =>
      port.postMessage({ type: "pane-state", state } satisfies AppNetworkFrameResponse),
    [port],
  );

  useEffect(() => {
    const onMessage = (message: AppNetworkFrameControlRequest) => {
      if (message.type === "configure") {
        setInitialData(message.initialData);
        setRevision((value) => value + 1);
        return;
      }
      if (message.type === "theme") {
        const next = readFrameTheme(message.theme);
        if (next) setHostTheme(next);
        return;
      }
      if (message.type === "picture") {
        port.postMessage({
          type: "request-result",
          requestId: message.requestId,
          result: pictureOfPane(),
        } satisfies AppNetworkFrameResponse);
        return;
      }
      if (message.type !== "command") return;
      const command = commandRef.current;
      Promise.resolve(
        command
          ? command(message.command)
          : Promise.reject(new Error(defineSourceText("Embedded network is not ready."))),
      ).then(
        (result) =>
          port.postMessage({
            type: "request-result",
            requestId: message.requestId,
            result,
          } satisfies AppNetworkFrameResponse),
        (error) =>
          port.postMessage({
            type: "request-result",
            requestId: message.requestId,
            error: error instanceof Error ? error.message : String(error),
          } satisfies AppNetworkFrameResponse),
      );
    };
    return subscribeToControls(onMessage);
  }, [port, subscribeToControls]);

  return (
    <StrictMode>
      <I18nProvider>
        <MemoryRouter
          initialEntries={[
            `/projects/${initial.projectId}/network/workspaces/app-embed`,
          ]}
        >
          <ScopedThemeProvider resolved={theme.mode} tone={theme.tone}>
            <ScopedAuthProvider user={user}>
              <ScopedActiveProjectProvider projectId={initial.projectId}>
                <EmbeddedProjectBranchProvider projectId={initial.projectId}>
                  <ConfirmProvider>
                    <ValueMenuContext.Provider value={openValueMenu}>
                      <div className="h-screen min-h-0 overflow-hidden bg-background text-foreground">
                        <AppEmbeddedNetworkPane
                          key={revision}
                          initialData={initialData}
                          commandRef={commandRef}
                          onCardLink={handleCardLink}
                          onOpenEntityPage={
                            initial.entityPages === false
                              ? undefined
                              : handleOpenEntityPage
                          }
                          onPaneState={handlePaneState}
                        />
                      </div>
                    </ValueMenuContext.Provider>
                  </ConfirmProvider>
                </EmbeddedProjectBranchProvider>
              </ScopedActiveProjectProvider>
            </ScopedAuthProvider>
          </ScopedThemeProvider>
        </MemoryRouter>
      </I18nProvider>
    </StrictMode>
  );
}

let readyTimer = window.setInterval(() => {
  window.top?.postMessage({ type: APP_NETWORK_FRAME_READY, id: embedId }, "*");
}, 250);

let connected = false;
function matchesHostOrigin(value: unknown, messageOrigin: string): boolean {
  if (typeof value !== "string") return false;
  try {
    const hostOrigin = new URL(value).origin;
    return (
      hostOrigin === messageOrigin &&
      hostOrigin === new URL(window.location.href).origin
    );
  } catch {
    return false;
  }
}

const handleConnect = async (
  event: MessageEvent<{ type?: unknown; id?: unknown; initial?: unknown }>,
) => {
  if (
    connected ||
    event.source !== window.top ||
    event.data?.type !== APP_NETWORK_FRAME_CONNECT ||
    event.data.id !== embedId ||
    !event.ports[0] ||
    !event.data.initial ||
    typeof event.data.initial !== "object"
  ) {
    return;
  }
  const received = event.data.initial as AppNetworkFrameInit;
  const theme = readFrameTheme(received.theme);
  if (
    !/^[0-9a-f-]{36}$/i.test(received.projectId) ||
    !matchesHostOrigin(received.hostOrigin, event.origin) ||
    !received.initialData ||
    typeof received.initialData !== "object" ||
    !theme
  ) {
    showStartupStatus("Lodge network connection was rejected.", true);
    return;
  }
  const initial: AppNetworkFrameInit = { ...received, theme };
  connected = true;
  window.clearTimeout(connectionTimeout);
  showStartupStatus("Loading Lodge network…");
  window.removeEventListener("message", handleConnect);
  const port = event.ports[0];
  const controls = attachAppNetworkFrameControlQueue(port);
  window.clearInterval(readyTimer);
  readyTimer = 0;
  const transport = transportFor(port);
  setApiFetchTransport(transport);
  installNativeFetchBridge(transport, initial.hostOrigin);
  installEmbeddedBasemapProtocol(initial.projectId);
  if (initial.pictures === true) keepDrawingsReadable();
  const user = await apiFetch<User>("/auth/me").catch(() => null);
  // The host page ships the root with an inline loading style — padding and
  // a fixed dark background behind the startup text. React renders INTO that
  // element, so left in place it framed every embedded pane with a 16px
  // near-black border in every theme. The pane paints its own themed ground
  // edge to edge; the placeholder chrome must go with the placeholder text.
  rootElement.removeAttribute("style");
  rootElement.removeAttribute("role");
  // Themed before the first render so the pane never paints in the wrong
  // mode; the root keeps it current as the host or the embed options change.
  applyTheme(embeddedNetworkTheme(initial.theme, initial.initialData));
  createRoot(rootElement).render(
    <EmbeddedNetworkRoot
      port={port}
      subscribeToControls={controls.subscribe}
      initial={initial}
      user={user}
    />,
  );
};
window.addEventListener("message", handleConnect);

window.top?.postMessage({ type: APP_NETWORK_FRAME_READY, id: embedId }, "*");
