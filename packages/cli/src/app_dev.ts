/**
 * Localhost-only credential-safe proxy for `lodge app dev`.
 *
 * Keeps the user's Lodge API key strictly server-side on 127.0.0.1 and forwards
 * `/__lodge_proxy/*` to the configured Lodge server with `Authorization: Bearer`
 * and optional `X-Lodge-Branch-Id`. Rejects non-localhost Host/Origin headers
 * so an external browser tab cannot pivot through the local dev proxy.
 */

import { createServer, type IncomingMessage, type Server, type ServerResponse } from "node:http";

export interface DevProxyOptions {
  baseUrl: string;
  apiKey: string;
  branchId?: string | null;
  port?: number;
}

const LOCAL_HOST_RE = /^(?:127\.0\.0\.1|localhost)(?::\d+)?$/i;
const LOCAL_ORIGIN_RE = /^https?:\/\/(?:127\.0\.0\.1|localhost)(?::\d+)?$/i;
const HOP_BY_HOP = new Set([
  "connection",
  "keep-alive",
  "proxy-authenticate",
  "proxy-authorization",
  "te",
  "trailers",
  "transfer-encoding",
  "upgrade",
  "host",
  "authorization",
  "cookie",
]);

function readBody(req: IncomingMessage): Promise<Buffer> {
  return new Promise((resolve, reject) => {
    const chunks: Buffer[] = [];
    req.on("data", (chunk: Buffer) => chunks.push(chunk));
    req.on("end", () => resolve(Buffer.concat(chunks)));
    req.on("error", reject);
  });
}

export function createLocalDevProxy(options: DevProxyOptions): Server {
  const upstreamBase = options.baseUrl.replace(/\/+$/, "");

  return createServer(async (req: IncomingMessage, res: ServerResponse) => {
    const hostHeader = req.headers.host ?? "";
    const originHeader = req.headers.origin;
    if (!LOCAL_HOST_RE.test(hostHeader)) {
      res.writeHead(403, { "Content-Type": "application/json" });
      res.end(JSON.stringify({ detail: "Refused non-localhost Host header." }));
      return;
    }
    if (originHeader && !LOCAL_ORIGIN_RE.test(originHeader)) {
      res.writeHead(403, { "Content-Type": "application/json" });
      res.end(JSON.stringify({ detail: "Refused cross-origin request to local Lodge dev proxy." }));
      return;
    }

    if (originHeader) {
      res.setHeader("Access-Control-Allow-Origin", originHeader);
      res.setHeader("Access-Control-Allow-Methods", "GET, POST, PUT, PATCH, DELETE, OPTIONS");
      res.setHeader("Access-Control-Allow-Headers", "Content-Type, X-Lodge-Branch-Id");
      res.setHeader("Vary", "Origin");
    }

    if (req.method === "OPTIONS") {
      res.writeHead(204);
      res.end();
      return;
    }

    const reqUrl = req.url ?? "/";
    if (reqUrl === "/__lodge_health") {
      res.writeHead(200, { "Content-Type": "application/json" });
      res.end(JSON.stringify({ ok: true, upstream: upstreamBase, branchId: options.branchId ?? null }));
      return;
    }

    const prefix = "/__lodge_proxy";
    if (!reqUrl.startsWith(`${prefix}/`) && reqUrl !== prefix) {
      res.writeHead(404, { "Content-Type": "application/json" });
      res.end(
        JSON.stringify({
          detail: "Use /__lodge_proxy/api/... to reach the authenticated Lodge API.",
        })
      );
      return;
    }

    const upstreamPath = reqUrl.slice(prefix.length) || "/";
    if (!upstreamPath.startsWith("/api/")) {
      res.writeHead(403, { "Content-Type": "application/json" });
      res.end(JSON.stringify({ detail: "Local dev proxy only forwards /api/* routes." }));
      return;
    }

    const forwardHeaders: Record<string, string> = {};
    for (const [key, value] of Object.entries(req.headers)) {
      const lower = key.toLowerCase();
      if (HOP_BY_HOP.has(lower) || value === undefined) continue;
      forwardHeaders[key] = Array.isArray(value) ? value.join(", ") : value;
    }
    forwardHeaders.Authorization = `Bearer ${options.apiKey}`;
    if (options.branchId && !forwardHeaders["x-lodge-branch-id"] && !forwardHeaders["X-Lodge-Branch-Id"]) {
      forwardHeaders["X-Lodge-Branch-Id"] = options.branchId;
    }

    try {
      const method = (req.method ?? "GET").toUpperCase();
      const body = method === "GET" || method === "HEAD" ? undefined : await readBody(req);
      const upstream = await fetch(`${upstreamBase}${upstreamPath}`, {
        method,
        headers: forwardHeaders,
        body: body && body.length > 0 ? new Uint8Array(body) : undefined,
      });

      const outHeaders: Record<string, string> = {};
      upstream.headers.forEach((val, key) => {
        const lower = key.toLowerCase();
        if (HOP_BY_HOP.has(lower) || lower === "set-cookie") return;
        outHeaders[key] = val;
      });
      if (originHeader) {
        outHeaders["Access-Control-Allow-Origin"] = originHeader;
        outHeaders.Vary = "Origin";
      }

      const buf = Buffer.from(await upstream.arrayBuffer());
      res.writeHead(upstream.status, outHeaders);
      res.end(buf);
    } catch (err) {
      res.writeHead(502, { "Content-Type": "application/json" });
      res.end(
        JSON.stringify({
          detail: `Upstream proxy error: ${err instanceof Error ? err.message : String(err)}`,
        })
      );
    }
  });
}

export function startLocalDevProxy(
  options: DevProxyOptions
): Promise<{ server: Server; url: string; port: number }> {
  return new Promise((resolve, reject) => {
    const server = createLocalDevProxy(options);
    server.on("error", reject);
    server.listen(options.port ?? 0, "127.0.0.1", () => {
      const addr = server.address();
      if (!addr || typeof addr === "string") {
        reject(new Error("Unable to determine bound dev proxy port."));
        return;
      }
      resolve({
        server,
        port: addr.port,
        url: `http://127.0.0.1:${addr.port}/__lodge_proxy`,
      });
    });
  });
}
