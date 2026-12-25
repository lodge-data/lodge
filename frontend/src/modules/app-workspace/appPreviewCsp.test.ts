import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { createContext, runInContext, runInNewContext } from "node:vm";
import { describe, expect, it, vi } from "vitest";
import {
  APP_PREVIEW_BOOTSTRAP_HASH,
  appNetworkEmbedCsp,
  appPreviewCsp,
} from "../../../appFrameCsp";
import { STATIC_ASSET_ORIGINS } from "./appCompilerModel";
import { APP_FRAME_SANDBOX } from "./appFrameSandbox";
import { APP_THEME_TOKEN_NAMES } from "./appTheme";

/**
 * The compiler decides which stylesheet origins may stay external; the preview
 * host's CSP decides which the browser will actually fetch. They live in
 * different files and neither can read the other at runtime, so a host added
 * to one and forgotten in the other fails silently: the build succeeds and the
 * font never loads. These tests are the join.
 */

const HOST_HTML = readFileSync(
  fileURLToPath(
    new URL("../../../public/app-preview-host.html", import.meta.url),
  ),
  "utf8",
);
const NETWORK_HOST_HTML = readFileSync(
  fileURLToPath(
    new URL("../../../app-network-embed-host.html", import.meta.url),
  ),
  "utf8",
);
const NETWORK_MAIN_SOURCE = readFileSync(
  fileURLToPath(
    new URL("../../../src/app-network-embed-main.tsx", import.meta.url),
  ),
  "utf8",
);
// The workspace preview and a published app's page share this handshake.
const EMBED_HOST_SOURCE = readFileSync(
  fileURLToPath(new URL("./useAppEmbeddedNetworks.ts", import.meta.url)),
  "utf8",
);
// The app server's locations live in app-server.conf, which nginx.conf includes.
const NGINX_CONFIG = ["nginx.conf", "app-server.conf"]
  .map((name) =>
    readFileSync(
      fileURLToPath(new URL(`../../../../nginx/${name}`, import.meta.url)),
      "utf8",
    ),
  )
  .join("\n");
const VITE_CONFIG = readFileSync(
  fileURLToPath(new URL("../../../vite.config.ts", import.meta.url)),
  "utf8",
);
const HOST_SCRIPT_MATCH = HOST_HTML.match(
  /<script id="lodge-app-preview-bootstrap">([\s\S]*?)<\/script>/,
);
if (!HOST_SCRIPT_MATCH) throw new Error("The preview host has no bootstrap.");
const HOST_SCRIPT = HOST_SCRIPT_MATCH[1];
const HOST_SCRIPT_HASH = `'sha256-${createHash("sha256")
  .update(HOST_SCRIPT)
  .digest("base64")}'`;
const TEST_ORIGIN = "http://localhost:5176";

function cspDirectives(): Map<string, string[]> {
  const directives = new Map<string, string[]>();
  for (const directive of appPreviewCsp(TEST_ORIGIN).split(";")) {
    const [name, ...values] = directive.trim().split(/\s+/);
    if (name) directives.set(name, values);
  }
  return directives;
}

describe("app preview CSP", () => {
  it("uses one host-aware response policy instead of a conflicting meta policy", () => {
    expect(HOST_HTML).not.toContain('http-equiv="Content-Security-Policy"');
    expect(HOST_SCRIPT_HASH).toBe(APP_PREVIEW_BOOTSTRAP_HASH);
  });

  it("boots the development renderer without an inline refresh dependency", () => {
    expect(NETWORK_HOST_HTML).not.toContain("/@react-refresh");
    expect(NETWORK_HOST_HTML).not.toContain(
      'http-equiv="Content-Security-Policy"',
    );
    expect(VITE_CONFIG).toContain('src: "/@id/@vitejs/plugin-react/preamble"');
    expect(VITE_CONFIG).toContain('injectTo: "head-prepend"');
    expect(VITE_CONFIG).toContain("appPreviewCsp(origin)");
    expect(VITE_CONFIG).toContain("appNetworkEmbedCsp(origin)");
    expect(appNetworkEmbedCsp(TEST_ORIGIN)).toContain(
      `script-src ${TEST_ORIGIN}`,
    );
    expect(NGINX_CONFIG).toContain("script-src $scheme://$host 'wasm-unsafe-eval';");
    expect(NGINX_CONFIG).not.toContain(
      "script-src 'self'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com",
    );
    expect(NETWORK_MAIN_SOURCE).toMatch(
      /port\.addEventListener\([\s\S]+?port\.start\(\)/,
    );
    expect(NETWORK_MAIN_SOURCE).toContain(
      "hostOrigin === new URL(window.location.href).origin",
    );
    expect(NETWORK_MAIN_SOURCE).toContain(
      "<EmbeddedProjectBranchProvider projectId={initial.projectId}>",
    );
  });

  it("gives the bridge port only to a frame of the app preview", () => {
    // Both ends of this handshake have to check their peer, and only the
    // renderer end did. The host used to accept READY from any window, so
    // generated app code could name a mounted embed id, post READY before the
    // renderer iframe finished loading, and take a port that proxies
    // authenticated project API calls. The guard is one clause in a React
    // effect and nothing renders that component under test, so pin it here
    // next to its mirror image above.
    const handshake = EMBED_HOST_SOURCE.slice(
      EMBED_HOST_SOURCE.indexOf("data?.type !== APP_NETWORK_FRAME_READY"),
      EMBED_HOST_SOURCE.indexOf("transfer: [channel.port2]"),
    );
    expect(handshake).not.toHaveLength(0);
    expect(handshake).toContain("isEmbeddedRendererWindow(");
    // Sender identity is the load-bearing check: both documents are sandboxed
    // to opaque origins, so event.origin is "null" for either of them.
    expect(handshake).not.toMatch(/event\.origin\s*===/);
  });

  it("keeps the fixed host sandboxed by response policy", () => {
    expect(cspDirectives().get("sandbox")).toEqual(APP_FRAME_SANDBOX.split(" "));
    // allow-forms only lets the submit event reach app code. form-action 'none'
    // keeps every real submission blocked.
    expect(cspDirectives().get("form-action")).toEqual(["'none'"]);
  });

  it("permits exactly the origins the compiler leaves external", () => {
    const directives = cspDirectives();
    for (const [directive, origins] of Object.entries(STATIC_ASSET_ORIGINS)) {
      const allowed = directives.get(directive);
      expect(
        allowed,
        `${directive} is missing from the preview CSP`,
      ).toBeDefined();
      for (const origin of origins) {
        expect(allowed).toContain(origin);
      }
      // Nothing beyond the allowlist and CSP keywords: a stray host here
      // would be reachable by the app but invisible to the compiler's check.
      const extraHosts = (allowed ?? []).filter(
        (value) =>
          !value.startsWith("'") &&
          value !== TEST_ORIGIN &&
          !origins.includes(value as never),
      );
      expect(extraHosts, `${directive} allows unlisted origins`).toEqual([]);
    }
  });

  it("keeps the app's own outbound requests off the network", () => {
    // Fonts are fetched and rendered. Anything the app wants to *talk to*
    // goes through the brokered RPC bridge instead, where it is allowlisted
    // per project and auditable, so this directive must stay closed.
    expect(cspDirectives().get("connect-src")).toEqual(["'none'"]);
  });

  it("allows only the Lodge network frame and refuses remote script and workers", () => {
    const directives = cspDirectives();
    expect(directives.get("script-src")).toEqual([HOST_SCRIPT_HASH, "blob:"]);
    expect(HOST_HTML).not.toContain("app-preview-host.js");
    expect(directives.get("frame-src")).toEqual([
      `${TEST_ORIGIN}/app-network-embed-host.html`,
    ]);
    expect(directives.get("worker-src")).toEqual(["'none'"]);
    expect(directives.get("object-src")).toEqual(["'none'"]);
    expect(directives.get("base-uri")).toEqual(["'none'"]);
    expect(directives.get("form-action")).toEqual(["'none'"]);
    // A nested app frame has an opaque origin and cannot match an ancestor
    // source. Embedding remains constrained by the parent's exact frame-src
    // plus the renderer's validated MessagePort handshake.
    expect(appNetworkEmbedCsp(TEST_ORIGIN)).not.toContain("frame-ancestors");
    expect(
      appNetworkEmbedCsp(TEST_ORIGIN)
        .split(";")
        .map((directive) => directive.trim()),
    ).toContain("worker-src blob:");
  });

  it("plays media only from playback capabilities and the app's own blobs", () => {
    // A playback URL grants one audio/video file by byte range; nothing else
    // on the Lodge origin is reachable as media, and connect-src stays closed.
    expect(cspDirectives().get("media-src")).toEqual([
      `${TEST_ORIGIN}/api/media/`,
      "blob:",
    ]);
    expect(NGINX_CONFIG).toContain("media-src $scheme://$host/api/media/ blob:;");
    expect(appNetworkEmbedCsp(TEST_ORIGIN)).toContain("media-src 'none';");
  });

  it("keeps the deployed response policy on the same hashed bootstrap", () => {
    // The map adds only hashes of hosts the frontend sync put in the volume,
    // so a deploy can reload nginx before it swaps the host.
    expect(NGINX_CONFIG).toContain(
      `script-src ${HOST_SCRIPT_HASH} $app_preview_served_hashes blob:;`,
    );
    expect(NGINX_CONFIG).toContain(
      `Content-Security-Policy "sandbox ${APP_FRAME_SANDBOX};`,
    );
    expect(NGINX_CONFIG).toMatch(
      new RegExp(`"sandbox ${APP_FRAME_SANDBOX};[^"]*form-action 'none';`),
    );
    expect(NGINX_CONFIG).toContain(
      "frame-src $scheme://$host/app-network-embed-host.html;",
    );
    expect(NGINX_CONFIG).toContain("frame-src 'none'; worker-src blob:;");
  });

  it("permits local worker bytes and WebAssembly only in the trusted renderer", () => {
    const renderer = appNetworkEmbedCsp(TEST_ORIGIN);
    expect(renderer).toContain("connect-src blob:;");
    expect(renderer).toContain(`script-src ${TEST_ORIGIN} 'wasm-unsafe-eval';`);
    expect(renderer).not.toContain("'unsafe-eval'");
    expect(renderer).not.toContain("script-src blob:");
    expect(appPreviewCsp(TEST_ORIGIN)).not.toContain("'wasm-unsafe-eval'");
    const deployed = NGINX_CONFIG.match(/location = \/app-network-embed-host\.html \{([\s\S]*?)\n {8}\}/)?.[1];
    expect(deployed).toContain(renderer.replaceAll(TEST_ORIGIN, "$scheme://$host"));
  });
});

describe("app preview theme boundary", () => {
  it("keeps an exact Lodge neutral-dark fallback instead of a separate app palette", () => {
    const css = readFileSync(new URL("../../index.css", import.meta.url), "utf8");
    const dark = css.match(/^\.dark \{([^}]+)\}/m)?.[1];
    expect(dark).toBeTruthy();
    for (const token of dark!.matchAll(/(--[\w-]+): ([^;]+);/g)) {
      expect(HOST_HTML.split("</style>")[0]).toContain(token[0]);
    }
  });

  it("provides Lodge workbench defaults while leaving app CSS last in the cascade", () => {
    const theme = readFileSync(
      fileURLToPath(
        new URL("../../../public/app-preview-theme.css", import.meta.url),
      ),
      "utf8",
    );
    expect(HOST_HTML).toContain('href="/app-preview-theme.css"');
    // Control defaults are compiled after Tailwind's preflight instead
    // (appControlBaseline.ts); here they would lose to it or to app classes.
    expect(theme).not.toMatch(/(^|[\s,}])(button|input|select|textarea)[\s,:{]/);
    expect(theme).toContain("font-variant-numeric: tabular-nums");
    expect(theme).toContain("@media (prefers-reduced-motion: reduce)");
    expect(HOST_SCRIPT).toContain('owner?.id === "lodge-app-default-theme"');
    expect(HOST_SCRIPT.indexOf("applyTheme(data.theme)")).toBeLessThan(
      HOST_SCRIPT.indexOf("style.textContent = data.css"),
    );
  });

  it("allowlists every transferred Lodge token and applies it before app CSS", () => {
    for (const token of APP_THEME_TOKEN_NAMES)
      expect(HOST_SCRIPT).toContain(token);
    expect(HOST_SCRIPT.indexOf("applyTheme(data.theme)")).toBeLessThan(
      HOST_SCRIPT.indexOf("style.textContent = data.css"),
    );
  });
});

describe("app preview RPC boundary", () => {
  it("reconstructs structured RPC failures as actionable errors", () => {
    expect(HOST_SCRIPT).toContain("new Error(data.error.message)");
    expect(HOST_SCRIPT).toContain("rpcError.code = data.error.code");
    expect(HOST_SCRIPT).toContain("rpcError.status = data.error.status");
    expect(HOST_SCRIPT).toContain("rpcError.details = data.error.details");
  });

  /**
   * The frame half of the large-read path. A result too big to structured-clone
   * arrives as a transferred buffer of UTF-8 JSON instead of a live object, and
   * the app is meant to be none the wiser: the same promise resolves with the
   * same value. Running the real bootstrap is the only way to check that, since
   * the buffer is only ever unpacked inside the sandboxed frame.
   */
  function bootPreviewFrame(): {
    context: Record<string, unknown>;
    port: {
      onmessage: ((event: MessageEvent) => void) | null;
      postMessage: ReturnType<typeof vi.fn>;
    };
  } {
    const parent = { postMessage: vi.fn() };
    const listeners = new Map<string, (event: MessageEvent) => void>();
    const port = {
      close: vi.fn(),
      onmessage: null as ((event: MessageEvent) => void) | null,
      postMessage: vi.fn(),
      start: vi.fn(),
    };
    const previewWindow = {
      addEventListener: vi.fn(
        (type: string, listener: (event: MessageEvent) => void) => {
          listeners.set(type, listener);
        },
      ),
      clearInterval: vi.fn(),
      clearTimeout: vi.fn(),
      location: { hash: "#preview-nonce-1234567890" },
      parent,
      removeEventListener: vi.fn(),
      setInterval: vi.fn(() => 17),
      setTimeout: vi.fn(() => 23),
    };
    const context = createContext({
      window: previewWindow,
      TextDecoder,
    }) as unknown as Record<string, unknown>;
    runInContext(HOST_SCRIPT, context as never);
    listeners.get("message")?.({
      data: {
        nonce: "preview-nonce-1234567890",
        type: "lodge-app-preview-connect",
      },
      ports: [port],
      source: parent,
    } as unknown as MessageEvent);
    return { context, port };
  }

  /**
   * A transferred buffer is rebuilt in the receiving realm, so the frame checks
   * `instanceof ArrayBuffer`. Allocating it with the frame's own constructors
   * keeps the test on that same footing; an ASCII body makes each character one
   * UTF-8 byte, so no encoder is needed inside the sandbox.
   */
  function transferredBuffer(
    context: Record<string, unknown>,
    body: string,
  ): ArrayBuffer {
    return runInContext(
      `((text) => {
        const buffer = new ArrayBuffer(text.length);
        const bytes = new Uint8Array(buffer);
        for (let index = 0; index < text.length; index += 1)
          bytes[index] = text.charCodeAt(index);
        return buffer;
      })(${JSON.stringify(body)})`,
      context as never,
    ) as ArrayBuffer;
  }

  it("resolves a transferred large result with the value it encodes", async () => {
    const { context, port } = bootPreviewFrame();
    const value = { entities: [{ name: "Jordan" }], hasMore: true };

    const pending = (
      context.__lodgeRpc as (method: string, args: unknown) => Promise<unknown>
    )("api", { path: "/ontology/entities/page" });
    const sent = port.postMessage.mock.calls[0][0] as { id: number };
    const resultBuffer = transferredBuffer(context, JSON.stringify(value));
    port.onmessage?.({
      data: { type: "rpc-result", id: sent.id, resultBuffer },
    } as MessageEvent);

    await expect(pending).resolves.toEqual(value);
  });

  it("rejects a transferred result that is not the JSON it claims", async () => {
    const { context, port } = bootPreviewFrame();

    const pending = (
      context.__lodgeRpc as (method: string, args: unknown) => Promise<unknown>
    )("api", { path: "/ontology/entities/page" });
    const sent = port.postMessage.mock.calls[0][0] as { id: number };
    const resultBuffer = transferredBuffer(context, "{not json");
    port.onmessage?.({
      data: { type: "rpc-result", id: sent.id, resultBuffer },
    } as MessageEvent);

    await expect(pending).rejects.toThrow(
      "Lodge data response could not be read.",
    );
  });
});

describe("app preview startup handshake", () => {
  it("re-announces readiness and accepts a replacement parent connection", () => {
    const parent = { postMessage: vi.fn() };
    const listeners = new Map<string, (event: MessageEvent) => void>();
    let intervalCallback: (() => void) | undefined;
    const previewPort = {
      close: vi.fn(),
      onmessage: null,
      postMessage: vi.fn(),
      start: vi.fn(),
    };
    const previewWindow = {
      addEventListener: vi.fn(
        (type: string, listener: (event: MessageEvent) => void) => {
          listeners.set(type, listener);
        },
      ),
      clearInterval: vi.fn(),
      location: { hash: "#preview-nonce-1234567890" },
      parent,
      removeEventListener: vi.fn(),
      setInterval: vi.fn((callback: () => void) => {
        intervalCallback = callback;
        return 17;
      }),
    };

    runInNewContext(HOST_SCRIPT, { window: previewWindow });

    expect(parent.postMessage).toHaveBeenCalledOnce();
    expect(parent.postMessage).toHaveBeenLastCalledWith(
      {
        nonce: "preview-nonce-1234567890",
        type: "lodge-app-preview-ready",
      },
      "*",
    );

    intervalCallback?.();
    expect(parent.postMessage).toHaveBeenCalledTimes(2);

    listeners.get("message")?.({
      data: {
        nonce: "preview-nonce-1234567890",
        type: "lodge-app-preview-connect",
      },
      ports: [previewPort],
      source: parent,
    } as unknown as MessageEvent);

    expect(previewPort.start).toHaveBeenCalledOnce();

    listeners.get("message")?.({
      data: {
        nonce: "preview-nonce-1234567890",
        type: "lodge-app-preview-probe",
      },
      ports: [],
      source: parent,
    } as unknown as MessageEvent);
    expect(parent.postMessage).toHaveBeenCalledTimes(3);

    const replacementPort = {
      close: vi.fn(),
      onmessage: null,
      postMessage: vi.fn(),
      start: vi.fn(),
    };
    listeners.get("message")?.({
      data: {
        nonce: "preview-nonce-1234567890",
        type: "lodge-app-preview-connect",
      },
      ports: [replacementPort],
      source: parent,
    } as unknown as MessageEvent);

    expect(previewPort.close).toHaveBeenCalledOnce();
    expect(replacementPort.start).toHaveBeenCalledOnce();
    expect(previewWindow.removeEventListener).not.toHaveBeenCalledWith(
      "message",
      expect.any(Function),
    );
  });
});
