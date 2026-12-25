import { APP_FRAME_SANDBOX } from "./src/modules/app-workspace/appFrameSandbox";

export const APP_PREVIEW_BOOTSTRAP_HASH =
  "'sha256-pWdaDZavYgE72zczHNvdcc7V3s8w2ITdd6Skf89XLZ0='";

export function appPreviewCsp(origin: string): string {
  return `sandbox ${APP_FRAME_SANDBOX}; default-src 'none'; script-src ${APP_PREVIEW_BOOTSTRAP_HASH} blob:; style-src ${origin} 'unsafe-inline' https://fonts.googleapis.com; img-src data: blob:; connect-src 'none'; font-src https://fonts.gstatic.com; media-src ${origin}/api/media/ blob:; object-src 'none'; frame-src ${origin}/app-network-embed-host.html; worker-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors ${origin}`;
}

export function appNetworkEmbedCsp(origin: string): string {
  // Intentionally omit frame-ancestors. The renderer sits below a sandboxed
  // app frame whose opaque origin cannot match any CSP ancestor source. The
  // parent preview restricts frame-src to this route, and the renderer remains
  // inert until it receives Lodge's validated MessagePort handshake.
  return `default-src 'none'; script-src ${origin} 'wasm-unsafe-eval'; style-src ${origin} 'unsafe-inline' https://fonts.googleapis.com; img-src ${origin} data: blob:; connect-src blob:; font-src ${origin} https://fonts.gstatic.com; media-src 'none'; object-src 'none'; frame-src 'none'; worker-src blob:; base-uri 'none'; form-action 'none'`;
}
