import type { AppThemeSnapshot } from "./appTheme";
import type { EmbeddedNetworkPaneState } from "./appEmbeddedNetworkState";
import { defineSourceText } from "@/lib/i18n";


export const APP_NETWORK_FRAME_READY = "lodge-app-network-frame-ready";
export const APP_NETWORK_FRAME_CONNECT = "lodge-app-network-frame-connect";

export interface AppNetworkFrameInit {
  projectId: string;
  hostOrigin: string;
  theme: AppThemeSnapshot;
  initialData: Record<string, unknown>;
  /** Whether the host can open an entity's Lodge page; a published app's
   *  visitors have no Lodge pages to open. Absent means it can. */
  entityPages?: boolean;
  /** Whether the host will ask for a picture of the pane. */
  pictures?: boolean;
}

export type AppNetworkFrameRequest =
  | {
      type: "fetch";
      requestId: number;
      path: string;
      init: SerializedRequestInit;
    }
  | {
      type: "cancel-fetch";
      requestId: number;
    }
  | {
      type: "command";
      requestId: number;
      command: Record<string, unknown>;
    }
  | {
      /** What the pane shows right now, answered with a request-result. */
      type: "picture";
      requestId: number;
    }
  | {
      type: "configure";
      initialData: Record<string, unknown>;
    }
  | {
      /** The host's theme changed; the pane re-themes in place. */
      type: "theme";
      theme: AppThemeSnapshot;
    };

export type AppNetworkFrameResponse =
  | {
      type: "fetch-result";
      requestId: number;
      status: number;
      statusText: string;
      headers: [string, string][];
      body: ArrayBuffer;
    }
  | {
      type: "fetch-stream-start";
      requestId: number;
      status: number;
      statusText: string;
      headers: [string, string][];
    }
  | {
      type: "fetch-stream-chunk";
      requestId: number;
      body?: ArrayBuffer;
      done: boolean;
      error?: string;
    }
  | {
      type: "request-result";
      requestId: number;
      result?: unknown;
      error?: string;
    }
  | {
      /** Unsolicited frame-to-host event: a summary-card action link was
       *  clicked. The host relays it to the app's onCardLink callback. */
      type: "card-link";
      action: string;
      entityId: string;
    }
  | {
      /** Unsolicited frame-to-host event: the card's "Open entity page" was
       *  clicked. The frame is sandboxed without popups, so the host opens
       *  the entity's page in a new tab. */
      type: "open-entity";
      entityId: string;
    }
  | {
      /** Unsolicited frame-to-host event: what the map is now showing. Sent
       *  only when the answer changed, so an idle map is silent. */
      type: "pane-state";
      state: EmbeddedNetworkPaneState;
    };

export interface SerializedRequestInit {
  method: string;
  headers: [string, string][];
  body:
    | null
    | string
    | ArrayBuffer
    | Blob
    | { formData: [string, string | Blob][] };
}

export function serializeRequestInit(init: RequestInit): SerializedRequestInit {
  if (init.body instanceof FormData) {
    return {
      method: init.method ?? "POST",
      headers: [...new Headers(init.headers).entries()].filter(
        ([name]) => name.toLowerCase() !== "content-type",
      ),
      body: { formData: [...init.body.entries()] },
    };
  }
  if (init.body instanceof URLSearchParams) {
    return {
      method: init.method ?? "GET",
      headers: [...new Headers(init.headers).entries()],
      body: init.body.toString(),
    };
  }
  if (
    init.body !== undefined &&
    init.body !== null &&
    typeof init.body !== "string" &&
    !(init.body instanceof ArrayBuffer) &&
    !(init.body instanceof Blob)
  ) {
    throw new Error(defineSourceText("Unsupported embedded network request body."));
  }
  return {
    method: init.method ?? "GET",
    headers: [...new Headers(init.headers).entries()],
    body: init.body ?? null,
  };
}
