import { defineConfig, type ProxyOptions } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";
import { createHash } from "node:crypto";
import { readFileSync, readdirSync } from "node:fs";
import { resolve } from "node:path";
import { appNetworkEmbedCsp, appPreviewCsp } from "./appFrameCsp";
import { maplibreWorkerPlugin } from "./maplibreWorkerPlugin";
import { appTailwindBase } from "./appTailwindBasePlugin.mjs";

type FrameBoundaryServer = {
  middlewares: {
    use: (
      handler: (
        request: { url?: string; headers: { host?: string } },
        response: { setHeader: (name: string, value: string) => void },
        next: () => void,
      ) => void,
    ) => void;
  };
};

// The app frames' Content-Security-Policy, which nginx sets in production.
// Set by both the dev server and `vite preview`, so a preview of the
// production bundle keeps the frames' boundary too.
function setFrameBoundary(server: FrameBoundaryServer) {
  server.middlewares.use((request, response, next) => {
    const host = request.headers.host ?? "127.0.0.1";
    const origin = `http://${host}`;
    if (request.url?.startsWith("/app-preview-host.html")) {
      response.setHeader("Content-Security-Policy", appPreviewCsp(origin));
    } else if (request.url?.startsWith("/app-network-embed-host.html")) {
      response.setHeader("Content-Security-Policy", appNetworkEmbedCsp(origin));
    }
    next();
  });
}

function appPreviewFrameBoundary() {
  return {
    name: "lodge-app-preview-frame-boundary",
    configureServer: setFrameBoundary,
    configurePreviewServer: setFrameBoundary,
  };
}

function appNetworkEmbedDevelopmentPreamble() {
  return {
    name: "lodge-app-network-embed-development-preamble",
    apply: "serve" as const,
    transformIndexHtml: {
      order: "post" as const,
      handler(_html: string, context: { path: string }) {
        if (context.path !== "/app-network-embed-host.html") return;
        // The renderer rejects inline scripts, including Vite's usual React
        // refresh bootstrap. Install the same bootstrap as an external module
        // before transformed React modules reference its globals.
        return [
          {
            tag: "script",
            attrs: {
              type: "module",
              src: "/@id/@vitejs/plugin-react/preamble",
            },
            injectTo: "head-prepend" as const,
          },
        ];
      },
    },
  };
}

const POSTHOG_STRIPPED_HEADERS = ["cookie", "authorization", "referer", "x-forwarded-for", "x-real-ip"];

/** Dev twin of nginx's `/ingest` locations (nginx/app-server.conf). */
function posthogProxy(target: string): ProxyOptions {
  return {
    target,
    changeOrigin: true,
    secure: true,
    rewrite: (path) => path.replace(/^\/ingest/, ""),
    configure: (proxy) => {
      proxy.on("proxyReq", (proxyReq) => {
        for (const name of POSTHOG_STRIPPED_HEADERS) proxyReq.removeHeader(name);
      });
      proxy.on("proxyRes", (proxyRes) => {
        delete proxyRes.headers["set-cookie"];
      });
    },
  };
}

// Unrelated deploys can reuse a preview. Include the virtual modules, SDK,
// compiler settings and pinned toolchain that determine the generated output.
function appCompilerId() {
  const hash = createHash("sha256");
  for (const directory of ["src/modules/app-workspace", "../sdks/typescript/src"]) {
    for (const name of readdirSync(resolve(__dirname, directory)).sort()) {
      if (!name.endsWith(".ts") || name.endsWith(".test.ts")) continue;
      hash.update(name).update(readFileSync(resolve(__dirname, directory, name)));
    }
  }
  for (const path of [
    "src/modules/network-analysis/network-binary-format.ts",
    "src/modules/network-analysis/nodeSize.ts",
    "appTailwindBasePlugin.mjs",
    "package-lock.json",
    "vite.config.ts",
  ]) {
    hash.update(readFileSync(resolve(__dirname, path)));
  }
  return hash.digest("hex");
}

export default defineConfig({
  define: {
    __LODGE_APP_COMPILER_ID__: JSON.stringify(appCompilerId()),
  },
  plugins: [
    maplibreWorkerPlugin(),
    appTailwindBase(__dirname),
    appPreviewFrameBoundary(),
    appNetworkEmbedDevelopmentPreamble(),
    react(),
    tailwindcss(),
  ],
  resolve: {
    alias: {
      "@": resolve(__dirname, "./src"),
      // The GPU graph renderer is its own package in this repository and the
      // network panes consume its source directly, so there is one renderer
      // and no published-copy drift.
      "@lodge-labs/gpu-graph": resolve(
        __dirname,
        "../packages/gpu-graph/src/index.ts",
      ),
    },
    // The package's source lives outside this directory, so without this its
    // deck.gl imports could resolve to a second copy. Two copies of deck.gl in
    // one page break layer identity checks and double the bundle.
    dedupe: ["@deck.gl/core", "@deck.gl/layers", "@luma.gl/core"],
  },
  server: {
    // Sandboxed app-network frames have an opaque origin. Their Lodge-owned
    // module graph is public static code and may load cross-origin in dev;
    // authenticated data still travels only over the private host bridge.
    cors: true,
    // The App Workspace SDK inlines the published SDK's ontology module.
    fs: {
      allow: [
        __dirname,
        resolve(__dirname, "../sdks/typescript/src"),
        resolve(__dirname, "../packages/gpu-graph/src"),
      ],
    },
    proxy: {
      "/api": {
        target: process.env.VITE_API_TARGET || "http://localhost:8000",
        changeOrigin: true,
        // X-Forwarded-Host keeps the browser's host visible to an API run
        // with LODGE_TRUST_PROXY_HEADERS (local custom-domain runs).
        xfwd: true,
      },
      // OAuth discovery for MCP clients lives at the origin root.
      "/.well-known/oauth-": {
        target: process.env.VITE_API_TARGET || "http://localhost:8000",
        changeOrigin: true,
      },
      // Product analytics, as nginx serves it in production: PostHog gets the
      // event payload without Lodge's cookies, token or the client address.
      // Only active when the dev server was started with VITE_POSTHOG_KEY.
      "/ingest/static": posthogProxy("https://us-assets.i.posthog.com"),
      "/ingest": posthogProxy("https://us.i.posthog.com"),
    },
  },
  build: {
    rollupOptions: {
      input: {
        main: resolve(__dirname, "index.html"),
        appNetworkEmbed: resolve(__dirname, "app-network-embed-host.html"),
      },
    },
  },
});
